"""同一物理段在不同扫描精度下核准结论一致；压线按合格处理。"""
from tests.base import ScenarioCase


class ResolutionTests(ScenarioCase):
    def _prepare_reel(self, callmark='R400'):
        self.call('register-reel', {
            'callmark': callmark, 'film_width': 35, 'shelf': 'F3',
            'first_frame': 1, 'last_frame': 120, 'orientation': 1,
        }, role='admin')

    def _strip(self, name, dpi, pixels, callmark='R400', run='R1', first=10, last=50):
        self.call('capture-strip', {
            'strip': name, 'callmark': callmark, 'first_frame': first,
            'last_frame': last, 'pixels': pixels, 'dpi': dpi,
            'run': run, 'direction': 1,
        }, role='operator')

    def _markers(self, strip, points):
        for frame, pixel in points:
            self.call('read-marker', {'strip': strip, 'frame': frame, 'pixel': pixel},
                      role='operator')

    def test_same_segment_passes_at_400_and_1200_dpi(self):
        # 400dpi：帧 10/30/50 对应像素 0/400/800，中间锚点偏离正好 1 像素。
        self._prepare_reel()
        self._strip('S400', dpi=400, pixels=800)
        self._markers('S400', [(10, 0), (30, 401), (50, 800)])
        low = self.call('fit-ruler', {'strip': 'S400', 'max_error': 1.0}, role='admin')
        self.assertEqual(low['available'], True)

        # 同一段以 1200dpi 重扫：像素坐标与容差都放大三倍，偏离 3 像素，结论必须相同。
        self._strip('S1200', dpi=1200, pixels=2400, run='R2')
        self._markers('S1200', [(10, 0), (30, 1203), (50, 2400)])
        high = self.call('fit-ruler', {'strip': 'S1200', 'max_error': 1.0}, role='admin')
        self.assertEqual(high['available'], True)
        # 归一化后的 worst 在两种精度下相等（400dpi 基准尺度）。
        self.assertAlmostEqual(low['worst'], high['worst'])

    def test_same_segment_fails_at_both_resolutions(self):
        self._prepare_reel('R401')
        # 中点偏离 2 个 400dpi 基准像素，严格超出容差 1.0。
        self._strip('B400', dpi=400, pixels=800, callmark='R401')
        self._markers('B400', [(10, 0), (30, 402), (50, 800)])
        self.rejected(409, 'fit-ruler', {'strip': 'B400', 'max_error': 1.0},
                      role='admin', code='uncalibrated_strip')

        # 同一段 1200dpi 重扫：偏离放大三倍为 6 像素，归一化后仍超差。
        self._strip('B1200', dpi=1200, pixels=2400, callmark='R401', run='R2')
        self._markers('B1200', [(10, 0), (30, 1206), (50, 2400)])
        self.rejected(409, 'fit-ruler', {'strip': 'B1200', 'max_error': 1.0},
                      role='admin', code='uncalibrated_strip')

    def test_residual_exactly_on_tolerance_line_passes(self):
        self._prepare_reel('R402')
        self._strip('LINE', dpi=400, pixels=800, callmark='R402')
        self._markers('LINE', [(10, 0), (30, 401), (50, 800)])
        # 归一化残差恰好等于容差，压线也算合格。
        response = self.call('fit-ruler', {'strip': 'LINE', 'max_error': 1.0},
                             role='admin')
        self.assertEqual(response['available'], True)
        self.assertLessEqual(response['worst'], 1.0)

    def test_tolerance_scales_threefold_at_1200_dpi(self):
        self._prepare_reel('R403')
        # 1200dpi 下 3 像素残差 = 400dpi 基准 1 像素，容差 1.0 压线通过。
        self._strip('T1200', dpi=1200, pixels=2400, callmark='R403')
        self._markers('T1200', [(10, 0), (30, 1203), (50, 2400)])
        response = self.call('fit-ruler', {'strip': 'T1200', 'max_error': 1.0},
                             role='admin')
        self.assertEqual(response['available'], True)
        self.assertAlmostEqual(response['worst'], 1.0)
