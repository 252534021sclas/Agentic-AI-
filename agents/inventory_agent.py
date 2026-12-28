from datetime import datetime, timedelta
import re

from database.db_setup import get_db_connection
from utils.gemini_chatbot import predict_inventory_restock
from services.notification_service import create_notification_record


def _today():
    return datetime.now().date().isoformat()


def _now():
    return datetime.now().isoformat(sep=' ')


def _to_date(value):
    if not value:
        return None
    try:
        return datetime.fromisoformat(str(value)).date()
    except ValueError:
        return None


def _status(qty, min_stock):
    if qty <= max(min_stock // 2, 10):
        return 'Critical'
    if qty <= min_stock:
        return 'Low Stock'
    return 'In Stock'


def _log(conn, item_id, action, old_val=None, new_val=None, actor_user_id=None, actor_role='Administrator', note=''):
    conn.execute(
        '''
        INSERT INTO inventory_audit_logs(inventory_item_id, action_type, old_value, new_value, actor_user_id, actor_role, note, created_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        ''',
        (item_id, action, str(old_val) if old_val is not None else None, str(new_val) if new_val is not None else None, actor_user_id, actor_role, note, _now()),
    )


def get_all_inventory(filters=None):
    filters = filters or {}
    conn = get_db_connection()
    where = ['1=1']
    params = []
    q = (filters.get('q') or '').strip().lower()
    if q:
        where.append('(lower(i.item_name) LIKE ? OR lower(i.item_code) LIKE ? OR lower(c.category_name) LIKE ? OR lower(s.supplier_name) LIKE ?)')
        params.extend([f'%{q}%', f'%{q}%', f'%{q}%', f'%{q}%'])
    if filters.get('status'):
        where.append('i.availability_status=?')
        params.append(filters['status'])
    rows = conn.execute(
        f'''
        SELECT i.id,i.item_id,i.item_code,i.item_name,c.category_name AS category,i.quantity AS stock_level,i.unit,
               i.reorder_level,i.min_stock_level,i.max_stock_level,i.expiry_date,i.storage_location,i.availability_status AS status,
               i.ai_prediction,i.last_updated,s.id AS supplier_id,s.supplier_name AS supplier
        FROM inventory_items i
        JOIN inventory_categories c ON c.id=i.category_id
        JOIN suppliers s ON s.id=i.supplier_id
        WHERE {' AND '.join(where)}
        ORDER BY i.availability_status DESC,i.quantity ASC
        ''',
        params,
    ).fetchall()
    conn.close()
    return rows


def get_inventory_stats():
    conn = get_db_connection()
    today = _today()
    stats = {
        'total_items': conn.execute('SELECT COUNT(*) FROM inventory_items').fetchone()[0],
        'low_stock': conn.execute('SELECT COUNT(*) FROM inventory_items WHERE availability_status="Low Stock"').fetchone()[0],
        'critical': conn.execute('SELECT COUNT(*) FROM inventory_items WHERE availability_status="Critical"').fetchone()[0],
        'in_stock': conn.execute('SELECT COUNT(*) FROM inventory_items WHERE availability_status="In Stock"').fetchone()[0],
        'pending_approval': conn.execute('SELECT COUNT(*) FROM reorder_requests WHERE status="Pending"').fetchone()[0],
        'near_expiry': conn.execute('SELECT COUNT(*) FROM inventory_items WHERE expiry_date IS NOT NULL AND julianday(expiry_date)-julianday(?) BETWEEN 0 AND 30', (today,)).fetchone()[0],
        'expired': conn.execute('SELECT COUNT(*) FROM inventory_items WHERE expiry_date IS NOT NULL AND date(expiry_date)<date(?)', (today,)).fetchone()[0],
        'out_of_stock': conn.execute('SELECT COUNT(*) FROM inventory_items WHERE quantity<=0').fetchone()[0],
    }
    conn.close()
    return stats


def get_expiry_alerts(days=30):
    conn = get_db_connection()
    rows = conn.execute(
        '''
        SELECT id,item_name,batch_number,expiry_date,quantity,unit,availability_status
        FROM inventory_items
        WHERE expiry_date IS NOT NULL AND date(expiry_date)<=date(?, '+' || ? || ' day')
        ORDER BY date(expiry_date) ASC
        ''',
        (_today(), int(days)),
    ).fetchall()
    conn.close()
    out = []
    for r in rows:
        remaining = (datetime.fromisoformat(r['expiry_date']).date() - datetime.now().date()).days
        out.append({**dict(r), 'days_remaining': remaining, 'alert_type': 'expired' if remaining < 0 else 'near_expiry'})
    return out


def _ensure_location(conn, name='Central Store', typ='central_store'):
    row = conn.execute('SELECT * FROM inventory_locations WHERE lower(location_name)=?', (name.lower(),)).fetchone()
    if row:
        return row
    base_code = 'LOC-' + (''.join([c for c in name.upper() if c.isalnum()])[:6] or 'STORE')
    code = base_code
    suffix = 1
    while conn.execute('SELECT 1 FROM inventory_locations WHERE location_code=?', (code,)).fetchone():
        code = f'{base_code}-{suffix}'
        suffix += 1
    conn.execute('INSERT INTO inventory_locations(location_code,location_name,location_type) VALUES(?,?,?)', (code, name, typ))
    return conn.execute('SELECT * FROM inventory_locations WHERE lower(location_name)=?', (name.lower(),)).fetchone()


def _maybe_reorder(conn, item_id, source='auto', requested_by_user_id=None):
    item = conn.execute('SELECT * FROM inventory_items WHERE id=?', (item_id,)).fetchone()
    if not item or int(item['quantity']) > int(item['min_stock_level']):
        return None
    pending = conn.execute('SELECT id FROM reorder_requests WHERE inventory_item_id=? AND status IN ("Pending","Approved")', (item_id,)).fetchone()
    if pending:
        return pending['id']
    qty = max(int(item['max_stock_level']) - int(item['quantity']), int(item['min_stock_level']))
    cur = conn.execute(
        '''
        INSERT INTO reorder_requests(inventory_item_id,supplier_id,current_quantity,suggested_quantity,threshold_quantity,status,source,requested_by_user_id,note,created_at)
        VALUES(?,?,?,?,?,'Pending',?,?,?,?)
        ''',
        (item_id, item['supplier_id'], item['quantity'], qty, item['min_stock_level'], source, requested_by_user_id, 'Threshold breach', _now()),
    )
    admins = conn.execute("SELECT id FROM users WHERE role='Administrator' AND is_active=1").fetchall()
    now_iso = _now()
    for a in admins:
        try:
            conn.execute(
                '''
                INSERT INTO notifications(user_id, audience_role, category, title, message, created_at)
                VALUES (?, 'Administrator', 'inventory', 'Low stock reorder request', ?, ?)
                ''',
                (a['id'], f"Reorder request created for {item['item_name']}. Current stock: {item['quantity']}.", now_iso),
            )
        except Exception:
            pass
    return cur.lastrowid


def predict_stock_needs():
    inventory = get_all_inventory()
    ai_text = predict_inventory_restock(inventory)
    if not ai_text or 'unavailable' in ai_text.lower():
        raise RuntimeError('Inventory prediction unavailable')
    conn = get_db_connection()
    updates = []
    for item in inventory:
        if item['status'] not in ('Low Stock', 'Critical'):
            continue
        suggestion = None
        for line in (ai_text or '').splitlines():
            if item['item_name'] in line:
                suggestion = line.strip()
                break
        if not suggestion:
            continue
        conn.execute('UPDATE inventory_items SET ai_prediction=?, last_updated=? WHERE id=?', (f'AI Insight: {suggestion}', _today(), item['id']))
        rid = _maybe_reorder(conn, item['id'], source='ai-prediction')
        updates.append({'item_name': item['item_name'], 'current_stock': item['stock_level'], 'suggested': max(40, int(item['stock_level']) + 40), 'reason': suggestion, 'reorder_request_id': rid})
    conn.commit()
    conn.close()
    return updates


def approve_restock(item_id):
    conn = get_db_connection()
    item = conn.execute('SELECT * FROM inventory_items WHERE id=?', (item_id,)).fetchone()
    if not item:
        conn.close()
        return {'success': False, 'message': 'Item not found'}
    pending = conn.execute('SELECT * FROM reorder_requests WHERE inventory_item_id=? AND status="Pending" ORDER BY id DESC LIMIT 1', (item_id,)).fetchone()
    add_amount = int(pending['suggested_quantity']) if pending else max(int(item['min_stock_level']), 40)
    old_qty = int(item['quantity'])
    new_qty = old_qty + add_amount
    status = _status(new_qty, int(item['min_stock_level']))
    conn.execute('UPDATE inventory_items SET quantity=?, availability_status=?, ai_prediction=?, last_updated=? WHERE id=?', (new_qty, status, 'Stock Level Optimal', _today(), item_id))
    conn.execute('INSERT INTO stock_batches(inventory_item_id,batch_number,quantity,expiry_date,received_date,purchase_price) VALUES(?,?,?,?,?,?)', (item_id, f'{item["batch_number"]}-R{datetime.now().strftime("%m%d")}', add_amount, item['expiry_date'] or (datetime.now().date() + timedelta(days=240)).isoformat(), _today(), item['purchase_price']))
    if pending:
        conn.execute('UPDATE reorder_requests SET status="Approved", approved_at=? WHERE id=?', (_now(), pending['id']))
    loc = _ensure_location(conn, item['storage_location'] or 'Central Store', 'store')
    loc_row = conn.execute('SELECT * FROM inventory_location_stock WHERE inventory_item_id=? AND location_id=?', (item_id, loc['id'])).fetchone()
    if loc_row:
        conn.execute('UPDATE inventory_location_stock SET quantity=?, updated_at=? WHERE id=?', (int(loc_row['quantity']) + add_amount, _now(), loc_row['id']))
    else:
        conn.execute('INSERT INTO inventory_location_stock(inventory_item_id,location_id,quantity,updated_at) VALUES(?,?,?,?)', (item_id, loc['id'], new_qty, _now()))
    _log(conn, item_id, 'RESTOCK_APPROVED', old_qty, new_qty, None, 'Administrator', f'+{add_amount}')
    conn.commit()
    conn.close()
    return {'success': True, 'message': f'Restock approved. Added {add_amount} units.'}


def add_inventory_item(item_name, category, stock_level, unit, supplier, expiry_date, min_stock_level=25, max_stock_level=500, location_name='Central Store', actor_user_id=None):
    conn = get_db_connection()
    cat = conn.execute('SELECT id,item_type FROM inventory_categories WHERE category_name=?', (category,)).fetchone()
    if not cat:
        item_type = 'equipment' if 'equipment' in category.lower() else 'consumable'
        conn.execute('INSERT INTO inventory_categories(category_name,item_type) VALUES(?,?)', (category, item_type))
        cat = conn.execute('SELECT id,item_type FROM inventory_categories WHERE category_name=?', (category,)).fetchone()
    sup = conn.execute('SELECT id FROM suppliers WHERE supplier_name=?', (supplier,)).fetchone()
    if not sup:
        code = f'SUP{int(datetime.now().timestamp()) % 100000:05d}'
        conn.execute(
            'INSERT INTO suppliers(supplier_code,supplier_name,contact_person,phone,email,address,city) VALUES(?,?,?,?,?,?,?)',
            (
                code,
                supplier,
                'Account Manager',
                f'98{int(datetime.now().timestamp()) % 100000000:08d}',
                f"{supplier.lower().replace(' ', '.')}@demo.local",
                'Vendor Address',
                'Mumbai',
            ),
        )
        sup = conn.execute('SELECT id FROM suppliers WHERE supplier_name=?', (supplier,)).fetchone()
    code = f'ITEM-{int(datetime.now().timestamp())}'
    status = _status(int(stock_level), int(min_stock_level))
    conn.execute(
        '''
        INSERT INTO inventory_items(item_id,item_code,item_name,item_type,category_id,supplier_id,quantity,unit,batch_number,expiry_date,reorder_level,min_stock_level,max_stock_level,purchase_price,selling_price,storage_location,availability_status,ai_prediction,last_updated)
        VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
        ''',
        (code, code, item_name, cat['item_type'], cat['id'], sup['id'], int(stock_level), unit, f'BATCH-{datetime.now().strftime("%m%d%H%M")}', expiry_date, int(min_stock_level), int(min_stock_level), int(max_stock_level), 100.0, None, location_name, status, 'Monitoring usage pattern', _today()),
    )
    item_id = conn.execute('SELECT last_insert_rowid()').fetchone()[0]
    conn.execute('INSERT INTO stock_batches(inventory_item_id,batch_number,quantity,expiry_date,received_date,purchase_price) VALUES(?,?,?,?,?,?)', (item_id, f'BATCH-{datetime.now().strftime("%m%d%H%M")}', int(stock_level), expiry_date, _today(), 100.0))
    loc = _ensure_location(conn, location_name, 'store')
    conn.execute('INSERT INTO inventory_location_stock(inventory_item_id,location_id,quantity,updated_at) VALUES(?,?,?,?)', (item_id, loc['id'], int(stock_level), _now()))
    _maybe_reorder(conn, item_id, source='manual-create', requested_by_user_id=actor_user_id)
    _log(conn, item_id, 'ITEM_CREATED', None, stock_level, actor_user_id, 'Administrator', 'Created inventory item')
    conn.commit()
    conn.close()
    return {'success': True, 'message': 'Inventory item added', 'item_id': item_id}


def update_stock_level(item_id, new_stock_level, actor_user_id=None, actor_role='Administrator', note='Manual stock update'):
    conn = get_db_connection()
    try:
        item = conn.execute('SELECT * FROM inventory_items WHERE id=?', (item_id,)).fetchone()
        if not item:
            return {'success': False, 'message': 'Item not found'}
        qty = int(new_stock_level)
        if qty < 0:
            return {'success': False, 'message': 'Stock level cannot be negative'}
        old_qty = int(item['quantity'])
        conn.execute('UPDATE inventory_items SET quantity=?, availability_status=?, last_updated=? WHERE id=?', (qty, _status(qty, int(item['min_stock_level'])), _today(), item_id))
        loc = _ensure_location(conn, item['storage_location'] or 'Central Store', 'store')
        loc_row = conn.execute('SELECT * FROM inventory_location_stock WHERE inventory_item_id=? AND location_id=?', (item_id, loc['id'])).fetchone()
        if loc_row:
            conn.execute('UPDATE inventory_location_stock SET quantity=?, updated_at=? WHERE id=?', (qty, _now(), loc_row['id']))
        else:
            conn.execute('INSERT INTO inventory_location_stock(inventory_item_id,location_id,quantity,updated_at) VALUES(?,?,?,?)', (item_id, loc['id'], qty, _now()))
        rid = _maybe_reorder(conn, item_id, source='manual-adjust')
        _log(conn, item_id, 'STOCK_UPDATED', old_qty, qty, actor_user_id, actor_role, note)
        conn.commit()
        return {'success': True, 'message': 'Stock updated', 'reorder_request_id': rid}
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def get_supplier_summary():
    conn = get_db_connection()
    rows = conn.execute(
        '''
        SELECT s.id,s.supplier_name,s.contact_person,s.phone,s.email,COUNT(DISTINCT i.id) AS item_count,
               COUNT(DISTINCT pr.id) AS purchase_orders,ROUND(AVG(pr.purchase_price),2) AS avg_purchase_price,ROUND(SUM(pr.total_cost),2) AS total_spend
        FROM suppliers s
        LEFT JOIN inventory_items i ON i.supplier_id=s.id
        LEFT JOIN purchase_records pr ON pr.supplier_id=s.id
        GROUP BY s.id
        ORDER BY total_spend DESC
        '''
    ).fetchall()
    conn.close()
    return [dict(r) for r in rows]


def get_usage_analytics(days=30):
    conn = get_db_connection()
    from_date = (datetime.now().date() - timedelta(days=int(days))).isoformat()
    dep = conn.execute('SELECT d.name AS department,COALESCE(SUM(iue.quantity),0) AS qty FROM departments d LEFT JOIN inventory_usage_events iue ON iue.department_id=d.id AND date(iue.created_at)>=date(?) GROUP BY d.id ORDER BY qty DESC', (from_date,)).fetchall()
    high = conn.execute('SELECT ii.item_name,SUM(iue.quantity) AS qty FROM inventory_usage_events iue JOIN inventory_items ii ON ii.id=iue.inventory_item_id WHERE date(iue.created_at)>=date(?) GROUP BY iue.inventory_item_id ORDER BY qty DESC LIMIT 10', (from_date,)).fetchall()
    daily = conn.execute('SELECT date(created_at) AS day,SUM(quantity) AS qty FROM inventory_usage_events WHERE date(created_at)>=date(?) GROUP BY date(created_at) ORDER BY day', (from_date,)).fetchall()
    conn.close()
    return {'department_usage': [dict(r) for r in dep], 'high_demand_items': [dict(r) for r in high], 'daily_usage': [dict(r) for r in daily]}


def predict_inventory_demand(days=60):
    month = datetime.now().month
    seasonal = 1.2 if month in (6, 7, 8, 12, 1) else 1.0
    out = []
    for row in get_usage_analytics(days=days)['high_demand_items']:
        daily = float(row['qty'] or 0) / max(int(days), 1)
        out.append({'item_name': row['item_name'], 'daily_avg': round(daily, 2), 'predicted_30_days': int(daily * 30 * seasonal), 'seasonal_factor': seasonal})
    return out


def get_location_stock(item_id=None):
    conn = get_db_connection()
    where = '1=1'
    params = []
    if item_id:
        where = 'ils.inventory_item_id=?'
        params = [item_id]
    rows = conn.execute(f'SELECT ils.id,ils.inventory_item_id,i.item_name,ils.location_id,l.location_name,l.location_type,ils.quantity,ils.updated_at FROM inventory_location_stock ils JOIN inventory_locations l ON l.id=ils.location_id JOIN inventory_items i ON i.id=ils.inventory_item_id WHERE {where} ORDER BY i.item_name,l.location_name', params).fetchall()
    conn.close()
    return [dict(r) for r in rows]


def create_stock_transfer(item_id, from_location_id, to_location_id, quantity, actor_user_id=None, actor_role='Administrator', note=''):
    conn = get_db_connection()
    qty = int(quantity)
    from_row = conn.execute('SELECT * FROM inventory_location_stock WHERE inventory_item_id=? AND location_id=?', (item_id, from_location_id)).fetchone()
    if not from_row:
        conn.close()
        return {'success': False, 'message': 'Source location stock record not found'}
    if int(from_row['quantity']) < qty:
        conn.close()
        return {'success': False, 'message': 'Insufficient stock in source location'}
    to_row = conn.execute('SELECT * FROM inventory_location_stock WHERE inventory_item_id=? AND location_id=?', (item_id, to_location_id)).fetchone()
    conn.execute('UPDATE inventory_location_stock SET quantity=?,updated_at=? WHERE id=?', (int(from_row['quantity']) - qty, _now(), from_row['id']))
    if to_row:
        conn.execute('UPDATE inventory_location_stock SET quantity=?,updated_at=? WHERE id=?', (int(to_row['quantity']) + qty, _now(), to_row['id']))
    else:
        conn.execute('INSERT INTO inventory_location_stock(inventory_item_id,location_id,quantity,updated_at) VALUES(?,?,?,?)', (item_id, to_location_id, qty, _now()))
    conn.execute('INSERT INTO inventory_transfer_logs(inventory_item_id,from_location_id,to_location_id,quantity,transferred_by_user_id,note,created_at) VALUES(?,?,?,?,?,?,?)', (item_id, from_location_id, to_location_id, qty, actor_user_id, note, _now()))
    total = conn.execute('SELECT COALESCE(SUM(quantity),0) FROM inventory_location_stock WHERE inventory_item_id=?', (item_id,)).fetchone()[0]
    old_qty = conn.execute('SELECT quantity FROM inventory_items WHERE id=?', (item_id,)).fetchone()[0]
    conn.execute('UPDATE inventory_items SET quantity=?,last_updated=? WHERE id=?', (total, _today(), item_id))
    _log(conn, item_id, 'TRANSFER', old_qty, total, actor_user_id, actor_role, note or 'Transfer')
    conn.commit()
    conn.close()
    return {'success': True, 'message': 'Stock transferred successfully'}


def create_reorder_request(item_id, requested_by_user_id=None, source='manual'):
    conn = get_db_connection()
    rid = _maybe_reorder(conn, int(item_id), source=source, requested_by_user_id=requested_by_user_id)
    if rid:
        conn.commit()
        conn.close()
        return {'success': True, 'message': 'Reorder request created', 'request_id': rid}
    conn.close()
    return {'success': False, 'message': 'Current stock is above threshold; reorder not required'}


def get_reorder_requests(status='Pending'):
    conn = get_db_connection()
    where = '1=1'
    params = []
    if status:
        where = 'rr.status=?'
        params = [status]
    rows = conn.execute(
        f'''
        SELECT rr.id, rr.inventory_item_id, i.item_name, rr.current_quantity, rr.suggested_quantity,
               rr.threshold_quantity, rr.status, rr.source, rr.note, rr.created_at, s.supplier_name
        FROM reorder_requests rr
        JOIN inventory_items i ON i.id=rr.inventory_item_id
        LEFT JOIN suppliers s ON s.id=rr.supplier_id
        WHERE {where}
        ORDER BY rr.created_at DESC
        ''',
        params,
    ).fetchall()
    conn.close()
    return [dict(r) for r in rows]


def consume_medicine(item_id, quantity, department_id=None, patient_id=None, location_id=None, usage_type='issue', remarks='', actor_user_id=None, actor_role='Administrator'):
    conn = get_db_connection()
    qty = int(quantity)
    item = conn.execute('SELECT * FROM inventory_items WHERE id=?', (item_id,)).fetchone()
    if not item:
        conn.close()
        return {'success': False, 'message': 'Inventory item not found'}
    exp = _to_date(item['expiry_date'])
    if exp and exp < datetime.now().date():
        conn.close()
        return {'success': False, 'message': 'Cannot issue expired medicine'}
    if int(item['quantity']) < qty:
        conn.close()
        return {'success': False, 'message': 'Insufficient stock'}
    new_qty = int(item['quantity']) - qty
    conn.execute('UPDATE inventory_items SET quantity=?, availability_status=?, last_updated=? WHERE id=?', (new_qty, _status(new_qty, int(item['min_stock_level'])), _today(), item_id))
    conn.execute('INSERT INTO inventory_usage_events(inventory_item_id,patient_id,department_id,location_id,quantity,usage_type,remarks,created_by_user_id,created_at) VALUES(?,?,?,?,?,?,?,?,?)', (item_id, patient_id, department_id, location_id, qty, usage_type, remarks, actor_user_id, _now()))
    rid = _maybe_reorder(conn, item_id, source='consumption')
    if new_qty <= 0:
        admins = conn.execute("SELECT id FROM users WHERE role='Administrator' AND is_active=1").fetchall()
        for a in admins:
            try:
                create_notification_record(
                    category='inventory',
                    title='Out of stock alert',
                    message=f"{item['item_name']} is out of stock after issuance.",
                    user_id=a['id'],
                    audience_role='Administrator',
                )
            except Exception:
                pass
    _log(conn, item_id, 'CONSUMED', item['quantity'], new_qty, actor_user_id, actor_role, remarks or usage_type)
    conn.commit()
    conn.close()
    return {'success': True, 'message': 'Stock deducted successfully', 'reorder_request_id': rid}


def check_stock_for_medicine(medicine_name, required_qty=1):
    conn = get_db_connection()
    row = conn.execute('SELECT id,item_name,quantity,unit,expiry_date FROM inventory_items WHERE lower(item_name) LIKE ? ORDER BY quantity DESC LIMIT 1', (f'%{medicine_name.lower()}%',)).fetchone()
    conn.close()
    if not row:
        return {'available': False, 'message': 'Medicine not found in inventory'}
    exp = _to_date(row['expiry_date'])
    if exp and exp < datetime.now().date():
        return {'available': False, 'message': 'Medicine batch is expired', 'item_id': row['id']}
    if int(row['quantity']) < int(required_qty):
        return {'available': False, 'message': f'Only {row["quantity"]} {row["unit"]} available', 'item_id': row['id']}
    return {'available': True, 'item_id': row['id'], 'item_name': row['item_name'], 'quantity': row['quantity'], 'unit': row['unit']}


def issue_medicine_from_prescription(medicine_name, quantity=1, patient_id=None, department_id=None, actor_user_id=None):
    chk = check_stock_for_medicine(medicine_name, required_qty=quantity)
    if not chk.get('available'):
        return {'success': False, 'message': chk.get('message', 'Medicine unavailable')}
    return consume_medicine(chk['item_id'], quantity, department_id=department_id, patient_id=patient_id, usage_type='prescription_issue', remarks=f'Issued against prescription: {medicine_name}', actor_user_id=actor_user_id, actor_role='Doctor')


def get_inventory_transactions(limit=300):
    conn = get_db_connection()
    rows = conn.execute('SELECT id,inventory_item_id,action_type,old_value,new_value,actor_user_id,actor_role,note,created_at FROM inventory_audit_logs ORDER BY created_at DESC,id DESC LIMIT ?', (int(limit),)).fetchall()
    conn.close()
    return [dict(r) for r in rows]


def get_inventory_overview():
    conn = get_db_connection()
    stats = get_inventory_stats()
    locs = conn.execute('SELECT l.location_name,l.location_type,COUNT(ils.id) AS tracked_items,COALESCE(SUM(ils.quantity),0) AS quantity FROM inventory_locations l LEFT JOIN inventory_location_stock ils ON ils.location_id=l.id GROUP BY l.id ORDER BY l.location_name').fetchall()
    pending = conn.execute('SELECT COUNT(*) FROM reorder_requests WHERE status=\"Pending\"').fetchone()[0]
    conn.close()
    return {**stats, 'pending_reorders': pending, 'location_summary': [dict(r) for r in locs]}


def handle_inventory_chat_command(message, user_role='Administrator', user_id=None):
    m = (message or '').lower().strip()
    if 'low stock' in m or 'out of stock' in m:
        rows = [dict(r) for r in get_all_inventory({'status': 'Low Stock'})] + [dict(r) for r in get_all_inventory({'status': 'Critical'})]
        rows = rows[:20]
        return {'success': True, 'response': 'No low stock items right now.' if not rows else 'Low stock items:\\n' + '\\n'.join([f"- {r['item_name']} | {r['stock_level']} {r['unit']} | {r['status']}" for r in rows]), 'data': rows}
    if 'expiry' in m:
        alerts = get_expiry_alerts(days=30)
        return {'success': True, 'response': 'No near-expiry items in the next 30 days.' if not alerts else 'Expiry alerts:\\n' + '\\n'.join([f"- {a['item_name']} | expiry {a['expiry_date']} | {a['alert_type']}" for a in alerts[:20]]), 'data': alerts[:20]}
    if 'reorder' in m and 'approve' in m:
        dm = re.search(r'(?:item|id|for)\\s*(\\d+)', m)
        if not dm:
            return {'success': False, 'response': 'Please provide item id to approve reorder.'}
        res = approve_restock(int(dm.group(1)))
        return {'success': res.get('success', False), 'response': res.get('message', 'Unable to approve reorder')}
    if 'reorder' in m and ('create' in m or 'request' in m):
        dm = re.search(r'(?:item|id|for)\\s*(\\d+)', m)
        if not dm:
            return {'success': False, 'response': 'Please provide item id for reorder request.'}
        conn = get_db_connection()
        rid = _maybe_reorder(conn, int(dm.group(1)), source='chatbot', requested_by_user_id=user_id)
        if rid:
            conn.commit()
        conn.close()
        return {'success': bool(rid), 'response': 'Reorder request created.' if rid else 'Current stock is above threshold; reorder not required.'}
    if 'transfer' in m:
        ids = re.findall(r'\\b\\d+\\b', m)
        if len(ids) < 4:
            return {'success': False, 'response': 'Please provide item id, from location id, to location id, and quantity.'}
        return create_stock_transfer(int(ids[0]), int(ids[1]), int(ids[2]), int(ids[3]), actor_user_id=user_id, actor_role=user_role, note='Chatbot transfer')
    if 'predict' in m and 'demand' in m:
        pred = predict_inventory_demand(days=60)
        return {'success': True, 'response': 'No demand trend data available yet.' if not pred else 'Predicted 30-day demand:\\n' + '\\n'.join([f"- {p['item_name']}: {p['predicted_30_days']} units" for p in pred[:12]]), 'data': pred[:12]}
    if 'usage' in m:
        top = get_usage_analytics(days=30)['high_demand_items'][:8]
        return {'success': True, 'response': 'No usage records found yet.' if not top else 'High-demand medicines:\\n' + '\\n'.join([f"- {x['item_name']}: {x['qty']} used" for x in top]), 'data': top}
    if 'inventory summary' in m or 'inventory status' in m or 'show inventory' in m:
        s = get_inventory_overview()
        return {'success': True, 'response': f"Inventory summary: total={s['total_items']}, low={s['low_stock']}, critical={s['critical']}, expired={s['expired']}, near-expiry={s['near_expiry']}, pending-reorders={s['pending_reorders']}."}
    return {'success': True, 'response': 'Inventory agent ready. Try: show low stock, show expiry alerts, create reorder for item 12, approve reorder for item 12, transfer item 4 from 1 to 2 qty 5, predict demand, show usage.'}

def appointment_supply_check(db,item_id,day):
    """An advisory check only. Never consume stock or infer treatment from visits."""
    row = db.execute("SELECT quantity,expiry_date FROM inventory_items WHERE id=?",(item_id,)).fetchone()
    if not row:
        return "unknown"
    expiry = _to_date(row["expiry_date"])
    return "available" if row["quantity"]>0 and (not expiry or expiry>=day) else "review"
