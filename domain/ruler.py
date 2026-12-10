"""校尺锚点、残差与折痕分边核准。

残差与容差统一换算到 400dpi 基准尺度，使同一条物理胶片在不同扫描精度下
得到相同的核准结论；压线按闭区间处理，残差等于容差也算合格。
"""
from hashlib import sha256
from statistics import median

from domain.strip import current
from domain.inputs import fail, integer, number, one, optional_text, rows, text

# 校尺残差归一化基准：每英寸 400 点。
BASE_DPI = 400
SIDES = ('left', 'right')


def read_marker(conn, body, role):
    strip = text(body, 'strip')
    frame = integer(body, 'frame')
    pixel = integer(body, 'pixel')
    capture, _ = current(conn, strip)
    if not capture['first_frame'] <= frame <= capture['last_frame'] or pixel > capture['pixels']:
        fail('Calibration point does not belong to strip image', code='marker_outside')

    row_id = conn.execute(
        'INSERT INTO markers (strip, frame, pixel) VALUES (?, ?, ?)',
        (strip, frame, pixel,),
    ).lastrowid

    recorded = one(
        conn,
        'SELECT strip, frame, pixel FROM markers WHERE rowid=?',
        (row_id,),
    )
    return {**dict(recorded), 'row_id': row_id}


def marker_list(conn, body, role):
    strip = text(body, 'strip')
    result = rows(
        conn,
        'SELECT frame, pixel FROM markers WHERE strip=? ORDER BY frame LIMIT 100',
        (strip,),
    )
    return {'count': len(result), 'records': result}


def measurements(conn, strip):
    return [(row['frame'], row['pixel']) for row in rows(conn,
            'SELECT frame,pixel FROM markers WHERE strip=? ORDER BY frame', (strip,))]


def digest(points):
    return sha256(repr(points).encode()).hexdigest()


def crease(conn, strip):
    return conn.execute(
        'SELECT after_frame FROM creases WHERE strip=? ORDER BY after_frame LIMIT 1',
        (strip,),
    ).fetchone()


def side_coverage(capture, side, crease_after):
    """折痕某一边覆盖的帧段：left 到折痕帧（含），right 从折痕后一帧起。"""
    if side == 'left':
        return capture['first_frame'], crease_after
    return crease_after + 1, capture['last_frame']


def register_crease(conn, body, role):
    strip = text(body, 'strip')
    after_frame = integer(body, 'after_frame')
    detail = text(body, 'detail')
    capture, _ = current(conn, strip)
    if not capture['first_frame'] <= after_frame < capture['last_frame']:
        fail('Crease must land between two frames inside the strip', code='crease_outside')
    if conn.execute('SELECT 1 FROM markers WHERE strip=? LIMIT 1', (strip,)).fetchone():
        fail('Register the crease before reading calibration markers', code='markers_exist')
    conn.execute(
        'INSERT INTO creases (strip, after_frame, detail) VALUES (?, ?, ?)',
        (strip, after_frame, detail),
    )
    recorded = one(
        conn,
        'SELECT strip, after_frame, detail FROM creases WHERE strip=? AND after_frame=?',
        (strip, after_frame),
    )
    return dict(recorded)


def normalize_error(raw_pixels, dpi):
    """把像素残差换算到 400dpi 基准尺度，扫描精度改变时结论保持一致。"""
    return raw_pixels * BASE_DPI / dpi


def fit_ruler(conn, body, role):
    key = text(body, 'strip')
    limit = number(body, 'max_error', 0.05, 100)
    capture, _ = current(conn, key)
    found_crease = crease(conn, key)
    if found_crease is None:
        side = 'full'
        cover_first, cover_last = capture['first_frame'], capture['last_frame']
    else:
        side = optional_text(body, 'side', None)
        if side not in SIDES:
            fail('A creased strip requires side left or right', 400, 'side_required')
        cover_first, cover_last = side_coverage(capture, side, found_crease['after_frame'])

    points = [(x, y) for x, y in measurements(conn, key) if cover_first <= x <= cover_last]
    if len(points) < 3:
        fail('Read at least three different target corners', code='too_few_markers')
    if len(points) > 60:
        fail('Choose at most sixty calibration corners', code='too_many_markers')
    slopes = [
        (y - other_y) / (x - other_x)
        for i, (x, y) in enumerate(points)
        for other_x, other_y in points[:i]
    ]
    slope = median(slopes)
    intercept = median(y - slope * x for x, y in points)
    # 残差先归一化再与归一化容差比较，压线（相等）也算合格。
    residuals = [
        normalize_error(abs(y - slope * x - intercept), capture['dpi'])
        for x, y in points
    ]
    worst = max(residuals)
    if slope * capture['direction'] <= 0 or worst > limit + 1e-9:
        fail('Inspect reversed target or inconsistent marker readings', code='uncalibrated_strip')

    previous = conn.execute(
        'SELECT COALESCE(MAX(edition),0) AS edition FROM rulers WHERE strip=? AND side=?',
        (key, side),
    ).fetchone()
    edition = previous['edition'] + 1
    # 机台一次只能挂一把尺：新尺挂上前先卸下同条带上在用的尺，历史行保留。
    conn.execute('UPDATE rulers SET mounted=0 WHERE strip=? AND mounted=1', (key,))
    conn.execute(
        'INSERT INTO rulers (strip, side, edition, slope, intercept, worst, anchors, '
        'marker_digest, strip_revision, mounted, cover_first_frame, cover_last_frame) '
        'VALUES (?,?,?,?,?,?,?,?,?,1,?,?)',
        (key, side, edition, slope, intercept, worst, len(points), digest(points),
         capture['revision'], cover_first, cover_last),
    )
    return inspect_ruler(conn, {'strip': key, 'side': side}, role)


def live_rulers(conn, strip):
    return rows(
        conn,
        'SELECT * FROM rulers WHERE strip=? AND mounted=1 ORDER BY side',
        (strip,),
    )


def get_live(conn, capture):
    """返回覆盖当前标记集且条带版本一致的在用尺；标记变化后旧尺立即失效。"""
    all_points = measurements(conn, capture['strip'])
    for installed in live_rulers(conn, capture['strip']):
        if installed['strip_revision'] != capture['revision']:
            continue
        points = [
            (x, y) for x, y in all_points
            if installed['cover_first_frame'] <= x <= installed['cover_last_frame']
        ]
        # 段内补点（含超差读数）改变锚点摘要即判定失效；段外晚到的尺标不参与摘要。
        if installed['marker_digest'] == digest(points):
            return installed
    return None


def inspect_ruler(conn, body, role):
    key = text(body, 'strip')
    capture, _ = current(conn, key)
    wanted = optional_text(body, 'side', None)
    installed = get_live(conn, capture)
    if installed is None or (wanted is not None and installed['side'] != wanted):
        reason = 'needs_target_read' if wanted is None else 'side_not_mounted'
        return {'available': False, 'strip': key, 'reason': reason,
                **({'side': wanted} if wanted is not None else {})}
    return {'available': True, 'strip': key, 'side': installed['side'],
            'edition': installed['edition'], 'anchors': installed['anchors'],
            'worst': installed['worst'], 'slope': installed['slope'],
            'cover_first_frame': installed['cover_first_frame'],
            'cover_last_frame': installed['cover_last_frame']}


def ruler_variants(conn, body, role):
    callmark = text(body, 'callmark')
    one(conn, 'SELECT 1 FROM reels WHERE callmark=?', (callmark,))
    data = rows(
        conn,
        'SELECT r.strip, r.side, r.edition, r.worst, r.anchors, r.mounted, '
        'r.cover_first_frame, r.cover_last_frame, s.disposition '
        'FROM rulers r JOIN strips s ON s.strip=r.strip '
        'WHERE s.callmark=? ORDER BY r.edition DESC, r.strip, r.side LIMIT 100',
        (callmark,),
    )
    return {
        'records': data,
        'count': len(data),
        'truncated': len(data) == 100,
    }


def ruler_audit(conn, body, role):
    strip = text(body, 'strip')
    item = one(
        conn,
        'SELECT strip, side, edition, slope, intercept, marker_digest, worst, '
        'mounted, cover_first_frame, cover_last_frame FROM rulers WHERE strip=? '
        'ORDER BY rowid DESC LIMIT 1',
        (strip,),
        'Unknown rulers reference',
    )
    return {**dict(item), 'found': True}


def last_certificate(conn, strip):
    """最近一次核准的尺（含已卸装/已失效），交班时仍查得到上次核准的帧段。

    折痕两边的 edition 各自从 1 起编号，因此按插入顺序（rowid）取最新一行，
    而不是按 edition 排序。
    """
    return conn.execute(
        'SELECT * FROM rulers WHERE strip=? ORDER BY rowid DESC LIMIT 1',
        (strip,),
    ).fetchone()


def strip_handover(conn, body, role):
    """交班视图：条带上选中（在用）的一整边帧段；另一边版面留给人工定位。"""
    strip = text(body, 'strip')
    capture, _ = current(conn, strip)
    found_crease = crease(conn, strip)
    installed = get_live(conn, capture)
    certificate = last_certificate(conn, strip)
    if installed is None:
        response = {'strip': strip, 'mounted': False,
                    'reason': 'no_live_ruler' if certificate is None else 'ruler_invalidated',
                    'manual_sides': ['full'] if found_crease is None else list(SIDES)}
        if certificate is not None:
            response['last_certificate'] = {
                'side': certificate['side'], 'edition': certificate['edition'],
                'first_frame': certificate['cover_first_frame'],
                'last_frame': certificate['cover_last_frame'],
            }
        return response
    manual = []
    if found_crease is not None:
        manual = [side for side in SIDES if side != installed['side']]
    return {
        'strip': strip,
        'mounted': True,
        'side': installed['side'],
        'edition': installed['edition'],
        'first_frame': installed['cover_first_frame'],
        'last_frame': installed['cover_last_frame'],
        'manual_sides': manual,
    }
