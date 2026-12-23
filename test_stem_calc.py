#!/usr/bin/env python3
"""Unit tests for deterministic math + unit conversion helpers (stem_calc.py)."""
import math
import unittest

import stem_calc


class CalculateTests(unittest.TestCase):
    def test_basic_arithmetic_and_precedence(self):
        self.assertEqual(stem_calc.calculate('2 + 3 * 4')['value'], 14)
        self.assertEqual(stem_calc.calculate('(2 + 3) * 4')['value'], 20)
        self.assertEqual(stem_calc.calculate('10 / 4')['display'], '2.5')
        self.assertEqual(stem_calc.calculate('17 % 5')['value'], 2)
        self.assertEqual(stem_calc.calculate('17 // 5')['value'], 3)
        self.assertEqual(stem_calc.calculate('-3 + +5')['value'], 2)

    def test_powers_roots_and_unicode_operators(self):
        self.assertEqual(stem_calc.calculate('2^10')['value'], 1024)
        self.assertEqual(stem_calc.calculate('2 ** 10')['value'], 1024)
        self.assertEqual(stem_calc.calculate('2 × 3 ÷ 4')['value'], 1.5)
        self.assertAlmostEqual(stem_calc.calculate('sqrt(81)')['value'], 9.0)
        self.assertAlmostEqual(stem_calc.calculate('√(144)')['value'], 12.0)
        self.assertAlmostEqual(stem_calc.calculate('root(27, 3)')['value'], 3.0)
        self.assertAlmostEqual(stem_calc.calculate('cbrt(-8)')['value'], -2.0)

    def test_trig_log_constants_and_rounding(self):
        self.assertAlmostEqual(stem_calc.calculate('sin(pi / 2)')['value'], 1.0)
        self.assertAlmostEqual(stem_calc.calculate('cos(0)')['value'], 1.0)
        self.assertAlmostEqual(stem_calc.calculate('log(1000)')['value'], 3.0)
        self.assertAlmostEqual(stem_calc.calculate('ln(e)')['value'], 1.0)
        self.assertAlmostEqual(stem_calc.calculate('log(8, 2)')['value'], 3.0)
        self.assertAlmostEqual(stem_calc.calculate('log2(1024)')['value'], 10.0)
        self.assertAlmostEqual(stem_calc.calculate('exp(0)')['value'], 1.0)
        self.assertEqual(stem_calc.calculate('round(3.14159, 2)')['value'], 3.14)
        self.assertEqual(stem_calc.calculate('abs(-7)')['value'], 7)
        self.assertEqual(stem_calc.calculate('max(2, 9, 4)')['value'], 9)
        self.assertEqual(stem_calc.calculate('min(2, 9, 4)')['value'], 2)
        self.assertEqual(stem_calc.calculate('gcd(12, 18)')['value'], 6)
        self.assertEqual(stem_calc.calculate('lcm(4, 6)')['value'], 12)
        self.assertEqual(stem_calc.calculate('comb(5, 2)')['value'], 10)
        self.assertEqual(stem_calc.calculate('perm(5, 2)')['value'], 20)
        self.assertEqual(stem_calc.calculate('factorial(5)')['value'], 120)
        self.assertAlmostEqual(stem_calc.calculate('hypot(3, 4)')['value'], 5.0)

    def test_cleanup_latex_percent_and_thousands(self):
        self.assertAlmostEqual(stem_calc.calculate(r'\frac{1}{4}')['value'], 0.25)
        self.assertAlmostEqual(stem_calc.calculate(r'\sqrt{16}')['value'], 4.0)
        self.assertAlmostEqual(stem_calc.calculate(r'2 \cdot \pi')['value'], 2 * math.pi)
        self.assertEqual(stem_calc.calculate('1,000 + 2,500')['value'], 3500)
        self.assertEqual(stem_calc.calculate('12 + 8 = ?')['value'], 20)
        res = stem_calc.calculate('50% * 200')
        # Bare % without a left operand is a syntax error; keep explicit error shape.
        self.assertFalse(res['ok'])

    def test_display_formats(self):
        self.assertEqual(stem_calc.calculate('1 / 3')['display'], '0.3333333333')
        self.assertEqual(stem_calc.calculate('1000000')['display'], '1000000')
        self.assertEqual(stem_calc.calculate('1.50')['display'], '1.5')
        self.assertEqual(stem_calc.calculate('0')['display'], '0')

    def test_rejects_unsafe_input_and_bad_syntax(self):
        bad = ['__import__("os")', 'open("/etc/passwd")', 'x + 1', 'lambda: 1', '2 ** 1000000',
               '9 ** 9 ** 9', 'sqrt(-4)', '1 / 0', '10 // 0', '10 % 0', 'factorial(-1)', 'factorial(2.5)',
               'factorial(200)', 'sqrt(1, 2)', 'foo(2)', '', '   ', '2 +', '(1 + 2', 'a[0]', '1 if 1 else 2',
               '2 + ' + '9' * 600, 'log(0)']
        for expr in bad:
            res = stem_calc.calculate(expr)
            self.assertFalse(res['ok'], expr)
            self.assertTrue(res['error'], expr)
        self.assertFalse(stem_calc.calculate(123)['ok'])
        self.assertFalse(stem_calc.calculate(['2+2'])['ok'])
        res = stem_calc.calculate('1+1')
        self.assertEqual(set(res), {'ok', 'expression', 'value', 'display'})


class HelperRequestTests(unittest.TestCase):
    def test_handle_request_dispatch(self):
        res = stem_calc.handle_request({'tool': 'calculate', 'expression': '6 * 7'})
        self.assertTrue(res['ok']); self.assertEqual(res['value'], 42)
        res = stem_calc.handle_request({'tool': 'convert_units', 'value': 2, 'from': 'km', 'to': 'm'})
        self.assertTrue(res['ok']); self.assertEqual(res['value'], 2000)
        res = stem_calc.handle_request({'tool': 'convert', 'value': 100, 'from_unit': 'c', 'to_unit': 'f'})
        self.assertTrue(res['ok']); self.assertAlmostEqual(res['value'], 212.0)
        self.assertFalse(stem_calc.handle_request({'tool': 'nope'})['ok'])
        self.assertFalse(stem_calc.handle_request('not a dict')['ok'])
        self.assertFalse(stem_calc.handle_request({'expression': '1/0'})['ok'])


class ConvertUnitsTests(unittest.TestCase):
    def assertConverts(self, value, src, dst, expected, places=6):
        res = stem_calc.convert_units(value, src, dst)
        self.assertTrue(res['ok'], res)
        self.assertAlmostEqual(res['value'], expected, places=places)
        self.assertIn(dst, res['display'])

    def test_length_mass_volume_time_data_speed_area(self):
        self.assertConverts(1, 'km', 'm', 1000)
        self.assertConverts(1, 'mi', 'km', 1.609344)
        self.assertConverts(12, 'in', 'cm', 30.48)
        self.assertConverts(1, 'kg', 'lb', 2.2046226218, places=5)
        self.assertConverts(16, 'oz', 'lb', 1.0, places=6)
        self.assertConverts(1, 'l', 'ml', 1000)
        self.assertConverts(1, 'gal', 'l', 3.785411784)
        self.assertConverts(2, 'h', 'min', 120)
        self.assertConverts(1, 'day', 's', 86400)
        self.assertConverts(1, 'gb', 'mb', 1000)
        self.assertConverts(1, 'gib', 'mib', 1024)
        self.assertConverts(36, 'km/h', 'm/s', 10.0)
        self.assertConverts(60, 'mph', 'km/h', 96.56064)
        self.assertConverts(1, 'acre', 'm2', 4046.8564224)
        self.assertConverts(1, 'ft2', 'm2', 0.09290304)

    def test_temperature_affine(self):
        self.assertConverts(0, 'C', 'F', 32.0)
        self.assertConverts(100, 'celsius', 'fahrenheit', 212.0)
        self.assertConverts(32, 'F', 'C', 0.0)
        self.assertConverts(0, 'C', 'K', 273.15)
        self.assertConverts(273.15, 'K', 'C', 0.0)
        self.assertConverts(-40, 'f', 'c', -40.0)
        self.assertConverts(25, '°C', '°F', 77.0)
        self.assertConverts(72, '°F', '°C', 22.222222, places=5)

    def test_aliases_and_errors(self):
        self.assertConverts(5, 'kilometers', 'miles', 3.1068559612, places=5)
        self.assertConverts(1, 'hours', 'seconds', 3600)
        self.assertConverts(1.5, 'kg', 'grams', 1500)
        for args in [(1, 'kg', 'm'), (1, 'nope', 'm'), ('abc', 'm', 'km'), (True, 'm', 'km'),
                     (float('nan'), 'm', 'km'), (float('inf'), 'm', 'km'), (1, '', 'm'), (1, 'm', '')]:
            res = stem_calc.convert_units(*args)
            self.assertFalse(res['ok'], args)
            self.assertTrue(res['error'])
        res = stem_calc.convert_units(1, 'kg', 'm')
        self.assertIn('cannot convert', res['error'])
        self.assertEqual(stem_calc.units_for('temperature'), ['c', 'f', 'k'])
        self.assertEqual(stem_calc.units_for('nope'), [])
        self.assertIn('m', stem_calc.units_for('length'))

    def test_numeric_answer_helpers(self):
        self.assertTrue(stem_calc.numeric_match(3.14159, 3.14, tolerance=0.01))
        self.assertTrue(stem_calc.numeric_match(100, 101, rel_tolerance=0.02))
        self.assertFalse(stem_calc.numeric_match(10, 12, tolerance=0.1))
        self.assertFalse(stem_calc.numeric_match('abc', 1))
        self.assertFalse(stem_calc.numeric_match(float('nan'), 1))
        self.assertEqual(stem_calc.parse_numeric_answer('5 m'), 5.0)
        self.assertEqual(stem_calc.parse_numeric_answer('1,200'), 1200.0)
        self.assertEqual(stem_calc.parse_numeric_answer('3/4'), 0.75)
        self.assertEqual(stem_calc.parse_numeric_answer('2.5e3'), 2500.0)
        self.assertIsNone(stem_calc.parse_numeric_answer('no number here'))
        self.assertIsNone(stem_calc.parse_numeric_answer(''))



class SymbolicTests(unittest.TestCase):
    def test_normalize_symbolic_latex_unicode_and_implicit_multiplication(self):
        self.assertEqual(stem_calc.normalize_symbolic('2x', ['x']), '2*x')
        self.assertEqual(stem_calc.normalize_symbolic('2(x+3)', ['x']), '2*(x+3)')
        self.assertEqual(stem_calc.normalize_symbolic('(x+1)(x-1)', ['x']), '(x+1)*(x-1)')
        self.assertEqual(stem_calc.normalize_symbolic('y = x^2 + 1', ['x']), 'x**2+1')
        self.assertEqual(stem_calc.normalize_symbolic('f(x)=2x', ['x']), '2*x')
        self.assertEqual(stem_calc.normalize_symbolic(r'\frac{x+1}{x-1}', ['x']), '((x+1)/(x-1))')
        self.assertEqual(stem_calc.normalize_symbolic(r'\sqrt{x^2}', ['x']), 'sqrt(x**2)')
        self.assertEqual(stem_calc.normalize_symbolic(r'2 \cdot \pi x', ['x']), '2*pi*x')
        self.assertEqual(stem_calc.normalize_symbolic('2xy', ['x', 'y']), '2*x*y')
        self.assertEqual(stem_calc.normalize_symbolic('3 × x ÷ 2', ['x']), '3*x/2')
        with self.assertRaises(stem_calc.CalcError):
            stem_calc.normalize_symbolic('x +', ['x'])
        with self.assertRaises(stem_calc.CalcError):
            stem_calc.normalize_symbolic('x', ['sin'])

    def test_evaluate_symbolic_binds_variables_and_rejects_unknowns(self):
        self.assertAlmostEqual(stem_calc.evaluate_symbolic('2x+1', {'x': 3}), 7)
        self.assertAlmostEqual(stem_calc.evaluate_symbolic(r'\frac{x}{2}', {'x': 5}), 2.5)
        self.assertAlmostEqual(stem_calc.evaluate_symbolic('sqrt(x)+pi', {'x': 16}), 4 + math.pi)
        for expr, env in [('x+y', {'x': 1}), ('x', {}), ('foo(x)', {'x': 1}), ('x', {'x': float('nan')}),
                          ('x', {'x': True}), ('x', {'sin': 2}), ('__import__("os")', {})]:
            with self.assertRaises(stem_calc.CalcError):
                stem_calc.evaluate_symbolic(expr, env)
        self.assertFalse(stem_calc.calculate('2x')['ok'])
        self.assertEqual(stem_calc.calculate('2 + 2')['value'], 4)

    def test_expressions_equivalent_algebra_and_latex(self):
        self.assertTrue(stem_calc.expressions_equivalent('(x+1)^2', 'x^2 + 2x + 1', ['x']))
        self.assertTrue(stem_calc.expressions_equivalent('(x-1)(x+1)', 'x^2 - 1', ['x']))
        self.assertTrue(stem_calc.expressions_equivalent(r'\frac{x^2-1}{x-1}', 'x+1', ['x']))
        self.assertTrue(stem_calc.expressions_equivalent('sin(x)^2 + cos(x)^2', '1', ['x']))
        self.assertTrue(stem_calc.expressions_equivalent('x + y', 'y + x', ['x', 'y']))
        self.assertTrue(stem_calc.expressions_equivalent(r'\frac{1}{2}', '0.5', []))
        self.assertFalse(stem_calc.expressions_equivalent('x + 1', 'x + 2', ['x']))
        self.assertFalse(stem_calc.expressions_equivalent('x', 'x + 1e-6', ['x']))
        self.assertTrue(stem_calc.expressions_equivalent('x', 'x + 1e-6', ['x'], tolerance=1e-5))
        self.assertFalse(stem_calc.expressions_equivalent('1', '2', []))

    def test_expressions_equivalent_poles_domains_and_validation_fail_closed(self):
        self.assertTrue(stem_calc.expressions_equivalent('1/x', '1/x', ['x']))
        self.assertTrue(stem_calc.expressions_equivalent('sqrt(x)', 'x^0.5', ['x']))
        self.assertFalse(stem_calc.expressions_equivalent('sqrt(x)', 'sqrt(x)+0.1', ['x']))
        self.assertFalse(stem_calc.expressions_equivalent('sqrt(-(x^2+1))', 'sqrt(-(x^2+1))', ['x']))
        self.assertFalse(stem_calc.expressions_equivalent('x', 'x', ['sin']))
        self.assertFalse(stem_calc.expressions_equivalent('x', 'x', ['pi']))
        self.assertFalse(stem_calc.expressions_equivalent('x', 'x', ['x', 'x']))
        self.assertFalse(stem_calc.expressions_equivalent('a+b+c+d+e', 'e+d+c+b+a', ['a', 'b', 'c', 'd', 'e']))
        self.assertFalse(stem_calc.expressions_equivalent('x', 'x', ['x'], samples=4))
        self.assertFalse(stem_calc.expressions_equivalent('x', 'x', ['x'], tolerance=-1))
        self.assertFalse(stem_calc.expressions_equivalent('x +', 'x', ['x']))
        self.assertFalse(stem_calc.expressions_equivalent('unknownfn(x)', 'unknownfn(x)', ['x']))
        self.assertFalse(stem_calc.expressions_equivalent(None, '1', []))

if __name__ == '__main__':
    unittest.main(verbosity=2)
