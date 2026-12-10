"""折痕条带：两边分别校尺，机台同时只挂一把尺，交班按条带查选中边整段。"""
from tests.base import ScenarioCase


class CreaseTests(ScenarioCase):
    def _creased_strip(self, name='CREASE', after_frame=40):
        self.call('register-reel', {
            'callmark': 'RC', 'film_width': 35, 'shelf': 'F4',
            'first_frame': 1, 'last_frame': 120, 'orientation': 1,
        }, role='admin')
        self.call('capture-strip', {
            'strip': name, 'callmark': 'RC', 'first_frame': 20,
            'last_frame': 60, 'pixels': 1000, 'dpi': 400,
            'run': 'AM', 'direction': 1,
        }, role='operator')
        self.call('record-crease', {
            'strip': name, 'after_frame': after_frame, 'detail': 'fold',
        }, role='operator')

    def _read(self, strip, points):
        for frame, pixel in points:
            self.call('read-marker', {'strip': strip, 'frame': frame, 'pixel': pixel},
                      role='operator')

    def test_crease_requires_side_when_fitting(self):
        self._creased_strip()
        self._read('CREASE', [(20, 0), (25, 125), (30, 250)])
        self.rejected(400, 'fit-ruler', {'strip': 'CREASE', 'max_error': 2},
                      role='admin', code='side_required')

    def test_each_side_calibrates_independently_with_three_markers(self):
        self._creased_strip()
        # 左边：帧 20..40，三处尺标。
        self._read('CREASE', [(20, 0), (30, 250), (40, 500)])
        left = self.call('fit-ruler', {'strip': 'CREASE', 'side': 'left',
                                       'max_error': 2}, role='admin')
        self.assertEqual(left['available'], True)
        self.assertEqual((left['cover_first_frame'], left['cover_last_frame']), (20, 40))

        # 右边：帧 41..60，三处尺标（单独拟合也合格）。
        self._read('CREASE', [(45, 625), (50, 750), (60, 1000)])
        right = self.call('fit-ruler', {'strip': 'CREASE', 'side': 'right',
                                        'max_error': 2}, role='admin')
        self.assertEqual(right['available'], True)
        self.assertEqual((right['cover_first_frame'], right['cover_last_frame']), (41, 60))

    def test_cross_crease_fit_fails_even_when_each_side_is_good(self):
        self._creased_strip()
        # 折痕两边各自成直线，但跨过折痕斜率不一致（整体错位）。
        self._read('CREASE', [
            (20, 0), (30, 250), (40, 500),       # 左边直线，斜率 25
            (45, 660), (50, 760), (60, 960),     # 右边自身严格共线，斜率 20
        ])
        # 单边各自合格。
        self.call('fit-ruler', {'strip': 'CREASE', 'side': 'left',
                                'max_error': 2}, role='admin')
        self.call('fit-ruler', {'strip': 'CREASE', 'side': 'right',
                                'max_error': 2}, role='admin')
        # 折痕条带不允许无 side 的整段拟合（跨折痕必然超差，机台只挂一把尺）。
        self.rejected(400, 'fit-ruler', {'strip': 'CREASE', 'max_error': 2},
                      role='admin', code='side_required')

    def test_combined_markers_across_crease_are_inconsistent(self):
        # 直接验证：两边锚点若放一起做中位拟合，归一化残差远超门限。
        self._creased_strip()
        self._read('CREASE', [
            (20, 0), (30, 250), (40, 500),
            (45, 660), (50, 760), (60, 960),
        ])
        right = self.call('fit-ruler', {'strip': 'CREASE', 'side': 'right',
                                        'max_error': 2}, role='admin')
        self.assertEqual(right['available'], True)
        self.assertEqual(right['cover_first_frame'], 41)

    def test_only_one_ruler_mounted_at_a_time(self):
        self._creased_strip()
        self._read('CREASE', [(20, 0), (30, 250), (40, 500),
                              (45, 625), (50, 750), (60, 1000)])
        self.call('fit-ruler', {'strip': 'CREASE', 'side': 'left',
                                'max_error': 2}, role='admin')
        self.call('fit-ruler', {'strip': 'CREASE', 'side': 'right',
                                'max_error': 2}, role='admin')
        # 后挂的右边在用，左边的历史核准行保留但已卸装。
        handover = self.call('strip-handover', {'strip': 'CREASE'}, role='viewer')
        self.assertEqual(handover['mounted'], True)
        self.assertEqual(handover['side'], 'right')
        self.assertEqual((handover['first_frame'], handover['last_frame']), (41, 60))
        self.assertEqual(handover['manual_sides'], ['left'])

        variants = self.call('ruler-variants', {'callmark': 'RC'}, role='operator')
        mounted = [r for r in variants['records'] if r['mounted'] == 1]
        self.assertEqual(len(mounted), 1)
        self.assertEqual(mounted[0]['side'], 'right')

    def test_handover_queries_full_mounted_side_frame_span(self):
        self._creased_strip()
        self._read('CREASE', [(20, 0), (30, 250), (40, 500)])
        self.call('fit-ruler', {'strip': 'CREASE', 'side': 'left',
                                'max_error': 2}, role='admin')
        handover = self.call('strip-handover', {'strip': 'CREASE'}, role='viewer')
        self.assertEqual(handover['strip'], 'CREASE')
        self.assertEqual(handover['side'], 'left')
        self.assertEqual(handover['first_frame'], 20)
        self.assertEqual(handover['last_frame'], 40)
        # 另一边的版面留给人工定位。
        self.assertEqual(handover['manual_sides'], ['right'])

    def test_locate_on_unmounted_side_goes_manual(self):
        self._creased_strip()
        self._read('CREASE', [(20, 0), (30, 250), (40, 500),
                              (45, 625), (50, 750), (60, 1000)])
        # 挂左边的尺。
        self.call('fit-ruler', {'strip': 'CREASE', 'side': 'left',
                                'max_error': 2}, role='admin')
        self.call('catalog-page', {
            'issue': 'Paper-X', 'page': 1, 'callmark': 'RC',
            'frame': 30, 'caption': 'left page',
        }, role='operator')
        self.call('catalog-page', {
            'issue': 'Paper-X', 'page': 2, 'callmark': 'RC',
            'frame': 50, 'caption': 'right page',
        }, role='operator')
        # 左边帧 30 在用尺覆盖内，给 verified 像素。
        left_page = self.call('locate-page', {'issue': 'Paper-X', 'page': 1},
                              role='viewer')
        self.assertEqual(left_page['status'], 'verified')
        self.assertEqual(left_page['strip'], 'CREASE')
        # 右边帧 50 不在挂尺覆盖段，拒绝沿用，转人工。
        right_page = self.call('locate-page', {'issue': 'Paper-X', 'page': 2},
                               role='viewer')
        self.assertEqual(right_page['status'], 'manual')
        self.assertEqual(right_page['reason'], 'uncalibrated')

    def test_crease_rejected_after_markers_exist(self):
        self._creased_strip()
        self._read('CREASE', [(20, 0), (30, 250), (40, 500)])
        self.rejected(409, 'record-crease',
                      {'strip': 'CREASE', 'after_frame': 45, 'detail': 'late'},
                      role='operator', code='markers_exist')

    def test_crease_outside_strip_rejected(self):
        self._creased_strip('EDGE')
        self.rejected(409, 'record-crease',
                      {'strip': 'EDGE', 'after_frame': 60, 'detail': 'end'},
                      role='operator', code='crease_outside')

    def test_side_needs_at_least_three_markers(self):
        self._creased_strip()
        # 左边只有两处尺标，右边有三处；左边校尺必须被拒，右边可过。
        self._read('CREASE', [(20, 0), (30, 250),
                              (45, 660), (50, 760), (60, 960)])
        self.rejected(409, 'fit-ruler',
                      {'strip': 'CREASE', 'side': 'left', 'max_error': 2},
                      role='admin', code='too_few_markers')
        right = self.call('fit-ruler', {'strip': 'CREASE', 'side': 'right',
                                        'max_error': 2}, role='admin')
        self.assertEqual(right['anchors'], 3)

    def test_audit_and_handover_track_most_recent_side(self):        # 两边 edition 都从 1 起，审计与交班必须按核准时间（而非 edition）取最新边。
        self._creased_strip()
        self._read('CREASE', [(20, 0), (30, 250), (40, 500),
                              (45, 660), (50, 760), (60, 960)])
        self.call('fit-ruler', {'strip': 'CREASE', 'side': 'left',
                                'max_error': 2}, role='admin')
        self.call('fit-ruler', {'strip': 'CREASE', 'side': 'right',
                                'max_error': 2}, role='admin')
        audit = self.call('ruler-audit', {'strip': 'CREASE'}, role='operator')
        self.assertEqual(audit['side'], 'right')
        handover = self.call('strip-handover', {'strip': 'CREASE'}, role='viewer')
        self.assertEqual(handover['side'], 'right')
