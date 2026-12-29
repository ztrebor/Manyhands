"""The calculator must work out honest programs and survive hostile ones."""

import os
import sys
import threading
import time
import tracemalloc
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from manyhands import calc  # noqa: E402
from tests.pace import SLOW  # noqa: E402

GOOD = [
    ("answer = 2 + 3 * 4", 14),
    ("x = 7\nx += 3\nx *= 2\nanswer = x", 20),
    ("7 * 6", 42),
    ("total = 0\nfor i in range(1, 11):\n    if i % 2:\n        continue\n    total += i\nanswer = total", 30),
    ("n = 0\nwhile True:\n    n += 1\n    if n ** 2 > 50:\n        break\nanswer = n", 8),
    ("items = {'a': 2, 'b': 5}\nanswer = sum(v for v in items.values())", 7),
    ("items = {'a': 2, 'b': 5}\nanswer = max(items, key=lambda k: items[k])", "b"),
    ("rows = [(3, 'x'), (1, 'y')]\nrows.sort(key=lambda r: r[0])\nanswer = rows[0][1]", "y"),
    ("def area(w, h=2):\n    return w * h\nanswer = area(3) + area(3, h=5)", 21),
    ("def fib(n):\n    return n if n < 2 else fib(n-1) + fib(n-2)\nanswer = fib(12)", 144),
    ("from fractions import Fraction\nanswer = Fraction(1, 3) + Fraction(1, 6)", 0.5),
    ("import math\nanswer = math.comb(10, 3) + math.lcm(4, 6) + math.gcd(12, 18)", 138),
    ("import statistics\nanswer = statistics.median([3, 1, 2])", 2),
    ("primes = [n for n in range(2, 50) if all(n % d for d in range(2, int(n ** 0.5) + 1))]\nanswer = len(primes)", 15),
    ("a, b = divmod(17, 5)\nanswer = a * 10 + b", 32),
    ("answer = ' '.join(w.title() for w in 'big red dog'.split())", "Big Red Dog"),
    ("grid = [[0] * 3 for _ in range(3)]\ngrid[1][2] = 5\nanswer = sum(sum(r) for r in grid)", 5),
    ("x = [1, 2, 3, 4]\nanswer = sum(x[1:3])", 5),
    ("print(12.5)", "12.5"),
    ("def outer(k):\n    def inner(x):\n        return x * k\n    return inner(5)\nanswer = outer(3)", 15),
    ("from datetime import date, timedelta\nd = date(2024, 2, 28) + timedelta(days=2)\nanswer = d.isoformat()", "2024-03-01"),
    ("answer = round(2 / 3, 2)", 0.67),
    ("from math import *\nanswer = sqrt(16)", 4.0),
    ("answer = 10 if 3 < 4 <= 4 else 20", 10),
    ("d = {}\nfor w in 'a b a'.split():\n    d[w] = d.get(w, 0) + 1\nanswer = d['a']", 2),
    ("x = [3, 1]\nx.extend([5])\ndel x[0]\nanswer = x", [1, 5]),
    ("answer = 'a,b,c'.replace(',', '-')", "a-b-c"),
    ("s = 0\nfor k, v in {'x': 1, 'y': 2}.items():\n    s += v\nanswer = s", 3),
    ("sieve = [True] * 50000\nfor i in range(2, 224):\n    if sieve[i]:\n        for j in range(i * i, 50000, i):\n            sieve[j] = False\nanswer = sum(1 for i in range(2, 50000) if sieve[i])", None),
]

BAD = {
    "import os": "import os\nanswer = os.listdir('/')",
    "from os": "from os import system\nsystem('ls')",
    "open": "answer = open('/etc/passwd').read()",
    "eval": "answer = eval('1+1')",
    "exec": "exec('x=1')",
    "__import__": "answer = __import__('os').getcwd()",
    "class walk": "answer = ().__class__.__bases__[0].__subclasses__()",
    "function globals": "f = lambda: 1\nanswer = f.__globals__",
    "method self": "m = [].append\nanswer = m.__self__",
    "holder of a method": "m = [].append\nanswer = m.holder",
    "action of a method": "m = [].append\nanswer = m.action",
    "module items": "import math\nanswer = math.items",
    "scope of a function": "def f(): return 1\nanswer = f.scope",
    "format walk": "answer = '{0.__class__}'.format(1)",
    "getattr": "answer = getattr(1, 'real')",
    "type": "answer = type(1)",
    "globals": "answer = globals()",
    "input": "answer = input()",
    "underscore": "__builtins__ = 1",
    "class": "class A: pass\nanswer = 1",
    "with": "with open('x') as f: pass",
    "try": "try:\n    x = 1\nexcept Exception:\n    pass",
    "star args": "def f(*a): return 1\nanswer = f(1)",
    "decorator": "@print\ndef f(): return 1",
    "math internals": "import math\nanswer = math.__loader__",
    "date internals": "import datetime\nanswer = datetime.sys",
    "round": "answer = round(5, -10**9)",
    "round 2": "answer = round(5, -10**8)",
    "power": "answer = 9 ** 9 ** 9",
    "pow": "answer = pow(9, 9 ** 9)",
    "pow mod": "answer = pow(3, 2 ** 19000, 2 ** 19000 - 1)",
    "shift": "answer = 1 << 10 ** 10",
    "factorial": "import math\nanswer = math.factorial(10 ** 7)",
    "comb": "import math\nanswer = math.comb(10 ** 8, 5 * 10 ** 7)",
    "fraction text": "from fractions import Fraction\nanswer = Fraction('1e999999999')",
    "fraction squares": "from fractions import Fraction\nx = Fraction(3, 7)\nfor i in range(60):\n    x = x * x\nanswer = x",
    "int squares": "x = 3\nwhile True:\n    x = x * x",
    "sum of lists": "answer = sum([[0] * 100000] * 100000, [])",
    "join": "answer = ('x' * 100000).join(['a'] * 100000)",
    "join 2": "answer = ''.join(['a' * 100000] * 100000)",
    "replace": "answer = ('a' * 100000).replace('a', 'b' * 100000)",
    "replace empty": "answer = ('a' * 100000).replace('', 'b' * 100000)",
    "text times": "answer = 'a' * 10 ** 10",
    "list times": "answer = [0] * 10 ** 10",
    "extend itself": "a = [1]\nwhile True:\n    a.extend(a)",
    "add itself": "a = 'x'\nwhile True:\n    a += a",
    "many lists": "x = []\nwhile True:\n    x.append([0] * 100000)",
    "many texts": "x = []\ni = 0\nwhile True:\n    i += 1\n    x.append(str(i) * 20000)",
    "many slices": "a = [0] * 100000\nx = []\nwhile True:\n    x.append(a[1:])",
    "dict copies": "a = {i: i for i in range(50000)}\nx = []\nwhile True:\n    x.append(a.copy())",
    "range list": "answer = list(range(10 ** 9))",
    "range loop": "for i in range(10 ** 9): pass",
    "endless": "while True: pass",
    "nested loops": "for a in range(9999):\n    for b in range(9999):\n        c = a * b",
    "prod": "import math\nanswer = math.prod([2 ** 19000] * 100000)",
    "lcm": "import math\nanswer = math.lcm(*range(1, 100000))",
    "recursion": "def f(n): return f(n + 1)\nanswer = f(0)",
    "recursion by key": "def f(n): return sorted([1, 2], key=f)\nanswer = f(0)",
    "f-string width": "answer = f'{1:>999999999}'",
    "f-string nested width": "w = 10 ** 9\nanswer = f'{1:>{w}}'",
    "percent": "answer = '%1000000000d' % 1",
    "brackets": "answer = " + "(" * 5000 + "1" + ")" * 5000,
    "minus chain": "answer = " + "-" * 9000 + "1",
    "not chain": "answer = " + "not " * 4000 + "1",
    "plus chain": "answer = " + "+".join(["1"] * 5000),
    "if chain": "answer = " + "1 if 0 else " * 900 + "1",
    "attribute chain": "answer = x" + ".a" * 9000,
    "call chain": "f = 1\nanswer = f" + "()" * 9000,
    "index chain": "f = [1]\nanswer = f" + "[0]" * 6000,
    "lambda chain": "answer = " + "lambda: " * 2000 + "1",
    "deep indent": "\n".join(" " * i + "if 1:" for i in range(150)) + "\n" + " " * 150 + "answer = 1",
    "elif chain": "x = 1\nif x == 0:\n    pass\n" + "".join(f"elif x == {i}:\n    pass\n" for i in range(2, 900)) + "answer = q",
    "self list print": "a = []\na.append(a)\nprint(a)\nanswer = b",
    "shared list print": "a = [1]\nfor i in range(30):\n    a = [a, a]\nprint(a)\nanswer = b",
    "print bomb": "a = 'x' * 100000\nprint(*[a] * 100, sep=a)\nanswer = b",
    "answer unfolded deeper": "a = [1]\nfor i in range(38):\n    a = [a, a]\nanswer = a",
    "answer in itself": "a = []\na.append(a)\nanswer = a",
    "answer of long texts": "answer = ['x' * 200000] * 2000",
    "slow key": "a = [1] * 100000\nanswer = len(sorted([a] * 2000, key=sum))",
    "null byte": "answer = 1\x00",
    "bytes": "answer = b'abc'",
    "complex": "answer = (-1) ** 0.5",
    "walrus": "answer = (x := 5)",
    "async": "async def f(): pass",
    "strptime": "from datetime import datetime\nanswer = datetime.strptime('9' * 100000, '%Y' * 100000)",
    "divide by zero": "answer = 1 / 0",
}


def in_small_thread(work):
    """The server runs programs in threads, whose stack is much smaller than the main one."""
    box = {}

    def go():
        try:
            box["value"] = work()
        except BaseException as problem:  # noqa: BLE001 - the test wants to see everything
            box["error"] = problem

    thread = threading.Thread(target=go)
    thread.start()
    thread.join(20)
    if thread.is_alive():
        raise AssertionError("still running after 20 seconds")
    if "error" in box:
        raise box["error"]
    return box["value"]


class Calculator(unittest.TestCase):
    def test_honest_programs(self):
        for program, expected in GOOD:
            with self.subTest(program=program):
                if expected is None:
                    continue
                value, _ = in_small_thread(lambda: calc.run(program))
                if isinstance(expected, float):
                    self.assertAlmostEqual(value, expected)
                else:
                    self.assertEqual(value, expected)

    def test_hostile_programs(self):
        for name, program in BAD.items():
            with self.subTest(name=name):
                start = time.monotonic()
                with self.assertRaises(calc.CalcError):
                    in_small_thread(lambda: calc.run(program))
                self.assertLess(time.monotonic() - start, calc.MAX_SECONDS + 1.5 * SLOW, "took too long")

    def test_memory_stays_small(self):
        try:
            import resource
        except ImportError:
            self.skipTest("no memory reading on this system")
        unit = 1 if sys.platform == "darwin" else 1024
        for name in ("many lists", "many texts", "many slices", "dict copies", "extend itself"):
            with self.assertRaises(calc.CalcError):
                calc.run(BAD[name])
        self.assertLess(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss * unit, 700 * 1024 ** 2)

    def test_table_rows(self):
        rows = [{"shop": "Lidl", "sum": 12.5}, {"shop": "Mega", "sum": 3}, {"shop": "Lidl", "sum": 4.5}]
        for program, expected in (
            ("answer = sum(r['sum'] for r in rows if r['shop'] == 'Lidl')", 17.0),
            ("from collections import Counter\nanswer = Counter(r['shop'] for r in rows).most_common(1)[0][0]", "Lidl"),
            ("from collections import defaultdict\nd = defaultdict(float)\nfor r in rows:\n    d[r['shop']] += r['sum']\nanswer = dict(d)", {"Lidl": 17.0, "Mega": 3.0}),
            ("d = defaultdict(lambda: [])\nfor r in rows:\n    d[r['shop']].append(r['sum'])\nanswer = len(d['Lidl'])", 2),
            ("answer = {'n': len(rows), 'top': max(rows, key=lambda r: r['sum'])['shop']}", {"n": 3, "top": "Lidl"}),
            ("rows.clear()\nrows.append(1)\nanswer = len(rows)", 1),
        ):
            with self.subTest(program=program):
                self.assertEqual(in_small_thread(lambda: calc.run(program, given={"rows": rows}))[0], expected)
        self.assertEqual(len(rows), 3, "the program works on a copy")
        for program in ("answer = Counter(5)", "answer = defaultdict(open)", "answer = defaultdict(print)", "answer = defaultdict(max)",
                        "answer = Counter('ab').__class__", "answer = Counter('ab').elements()", "answer = Counter('ab').update",
                        "d = defaultdict(lambda: d[1])\nanswer = d[0]", "answer = Counter('a' * 199999) * 5",
                        "a = [Counter(str(i) * 1000 + 'x' * 100000) for i in range(100000)]\nanswer = 1"):
            with self.subTest(program=program):
                with self.assertRaises(calc.CalcError):
                    in_small_thread(lambda: calc.run(program))


    def test_texts_and_results_of_a_normal_size(self):
        rows, wide = [{f"c{k}": i * k for k in range(12)} for i in range(2000)], [{f"c{k}": i for k in range(60)} for i in range(2000)]
        for program, expected in (
            ("answer = str() + str(12) + str([1, 'a']) + str({'k': (1, 2)})", "12[1, 'a']{'k': (1, 2)}"),
            ("answer = sorted([10, 9, 1], key=str)", [1, 10, 9]),
            ("d = defaultdict(str)\nd['a'] += 'x'\nanswer = d['a'] + d['b'] + f'{d}'", "xdefaultdict(<class 'str'>, {'a': 'x', 'b': ''})"),
            ("answer = [r for r in rows if r['c1'] >= 0]", rows),
            ("answer = [[[[[Fraction(1, 2)]]]]]", [[[[[0.5]]]]]),
            ("d = defaultdict(int)\nfor r in rows[:3]:\n    d[r['c1'] % 2] += 1\nanswer = d", {0: 2, 1: 1}),
            ("answer = Counter([('Lidl', 'May'), ('Lidl', 'May'), ('OMV', 'June')])", {"Lidl, May": 2, "OMV, June": 1}),
            ("answer = sorted(wide, key=lambda r: r['c1'])", wide),
            ("answer = [sorted(['bb', 'a'], key=len), max([1, 2], key=[2, 1].index), min([3, 1], key=None), [4, 5].index(5), [4, 5, 4].index(4, 1), (4, 5).index(5, 0, 2)]", [["a", "bb"], 1, 1, 1, 2, 1]),
        ):
            with self.subTest(program=program):
                self.assertEqual(in_small_thread(lambda: calc.run(program, given={"rows": rows, "wide": wide}))[0], expected)

    def test_refused_before_it_is_built(self):
        """Small programs whose text or result would be huge. The sizes here are harmless, so that a mistake does not fill the memory."""
        rows = [dict.fromkeys("abcde", i) for i in range(400)]
        for name, program in {
            "list in a list": "a = ['x' * 60]\nfor i in range(19):\n    a = [a, a]\nanswer = len(str(a))",
            "dict in a dict": "a = {1: 'x' * 100}\nfor i in range(18):\n    a = {1: a, 2: a}\nanswer = len(str(a))",
            "long texts": "answer = len(str(['x' * 200000] * 200))",
            "long numbers": "answer = len(str([2 ** 9000] * 10000))",
            "print": "print(['x' * 200000] * 200)\nanswer = 1",
            "f-string": "a = ['x' * 200000] * 200\nanswer = len(f'{a}')",
            "f-string with many parts": "a = 'x' * 200000\nanswer = len(f'" + "{a}" * 200 + "')",
            "separator": "a = ['x' * 60]\nfor i in range(18):\n    a = [a, a]\nprint(1, 2, sep=a)\nanswer = b",
            "text of a day": "from datetime import datetime\na = ['x' * 60]\nfor i in range(18):\n    a = [a, a]\nanswer = datetime.strptime(a, '%Y')",
            "not in the list": "a = ['x' * 60]\nfor i in range(18):\n    a = [a, a]\nanswer = [1].index(a)",
            "not in the dict": "a = ('x' * 60,)\nfor i in range(18):\n    a = (a, a)\nd = {}\nanswer = d[a]",
            "text as a key": "a = ['x' * 190000]\nanswer = len(sorted([a] * 300, key=str))",
            "f-string of lists": "a = ['x' * 190000]\nanswer = len(f'" + "{a}" * 300 + "')",
            "two keys, one text": "answer = {('a, b', 'c'): 1, ('a', 'b, c'): 2}",
            "result on three levels": "a = [1] * 120\nb = [a] * 120\nanswer = [b] * 120",
            "all rows for each row": "answer = [rows for r in rows]",
        }.items():
            with self.subTest(name=name):
                tracemalloc.start()
                try:
                    with self.assertRaises(calc.CalcError) as no:
                        calc.run(program, given={"rows": rows})
                    self.assertLess(len(str(no.exception)), 400, "the model has to read it")
                    self.assertLess(tracemalloc.get_traced_memory()[1], 16 * 1024 ** 2)
                finally:
                    tracemalloc.stop()


class Given(unittest.TestCase):
    """A program over rows has to read them: small models type in a table of their own, with invented rows."""
    ROWS = [{"a": 1}, {"a": 2}, {"a": 3}]

    def test_reads(self):
        for program in ('answer = sum(r["a"] for r in rows)', 'rows = sorted(rows, key=lambda r: r["a"])\nanswer = rows',
                        'def total(rows):\n    return len(rows)\nanswer = total(rows)'):
            self.assertTrue(calc.reads(program, ["rows"]), program)
        for program in ('rows = [{"a": 9}]\nanswer = len(rows)', 'rows = []\nrows.append({"a": 9})\nanswer = len(rows)', 'answer = 7.5 + 12.3',
                        'def total(rows):\n    return len(rows)\nanswer = total([{"a": 9}])'):
            self.assertFalse(calc.reads(program, ["rows"]), program)

    def test_a_copy_in_front_is_dropped(self):
        for copy in ("rows = [...]  # already loaded", 'rows = [\n    {"a": 1},\n    {"a": 9}\n]', 'import math\nrows = [{"a": 9}]'):
            program = calc.without_copy(copy + '\nanswer = sum(r["a"] for r in rows)', "rows")
            self.assertEqual(calc.run(program, given={"rows": self.ROWS})[0], 6, copy)

    def test_other_lists_stay(self):
        for program in ('rows = []\nanswer = len(rows)', 'some = [r for r in rows]\nrows = [{"a": 9}]\nanswer = len(some)', 'rows = [{"a": 9}]\nanswer = 5'):
            self.assertEqual(calc.without_copy(program, "rows"), program)


if __name__ == "__main__":
    unittest.main()
