"""Run a small program that a language model wrote, without trusting it.

Small models are poor at arithmetic and decent at writing down the steps. So the model writes the
steps as a few lines of Python, and this file works them out. It does NOT use exec or eval: it walks
the parsed program and carries out only the operations listed here. There is no way to reach files,
the network, other programs or this program's own memory, on any operating system, because no such
operation exists in this small language. Steps, sizes and time are limited.
"""

from __future__ import annotations

import ast
import collections
import copy
import datetime
import math
import operator
import re
import statistics
import time
from fractions import Fraction
from typing import Any, Callable, Dict, Iterable, List, Optional, Tuple


class CalcError(ValueError):
    """The program cannot be worked out here. The message is plain and can be shown to the model."""


MAX_STEPS = 400_000
MAX_SECONDS = 2.0
MAX_TEXT = 20_000            # characters of the program itself
MAX_ITEMS = 200_000          # items in one list, set, dict or text
MAX_BITS = 20_000            # size of one whole number
MAX_CELLS = 8_000_000        # everything the program builds, added up (about 64 MB at worst)
MAX_DEPTH = 40


class _Break(Exception):
    pass


class _Continue(Exception):
    pass


class _Return(Exception):
    def __init__(self, value: Any):
        self.value = value


def _power(base: Any, exponent: Any) -> Any:
    if isinstance(base, (int, Fraction)) and isinstance(exponent, int) and not isinstance(base, bool):
        size = base.bit_length() if isinstance(base, int) else max(base.numerator.bit_length(), base.denominator.bit_length())
        if size * abs(exponent) > MAX_BITS:
            raise CalcError("a number got too large")
    return operator.pow(base, exponent)


def _repeat(left: Any, right: Any) -> Any:
    for items, times in ((left, right), (right, left)):
        if isinstance(items, (str, list, tuple)) and isinstance(times, int) and len(items) * max(times, 0) > MAX_ITEMS:
            raise CalcError("a list or text got too long")
    if isinstance(left, int) and isinstance(right, int) and left.bit_length() + right.bit_length() > MAX_BITS:
        raise CalcError("a number got too large")
    return operator.mul(left, right)


def _bits(value: Any) -> int:
    if isinstance(value, Fraction):
        return max(value.numerator.bit_length(), value.denominator.bit_length())
    return value.bit_length() if isinstance(value, int) else 0


def _numbers(items: Any) -> List[Any]:
    out = list(items)
    if not all(isinstance(i, (int, float, Fraction)) for i in out):
        raise CalcError("this needs a list of numbers")
    return out


def _sum(items: Any, start: Any = 0) -> Any:
    return sum(_numbers(items), _numbers([start])[0])      # sum() of lists would copy them over and over


def _prod(items: Any, start: Any = 1) -> Any:
    out = start
    for item in _numbers(items):
        if _bits(out) + _bits(item) > MAX_BITS:
            raise CalcError("a number got too large")
        out = out * item
    return out


def _lcm(*numbers: int) -> int:
    out = 1
    for n in numbers:
        out = abs(out * n) // math.gcd(out, n) if n else 0
        if _bits(out) > MAX_BITS:
            raise CalcError("a number got too large")
    return out


def _round(value: Any, digits: Any = None) -> Any:
    if digits is not None and abs(digits) > 400:           # round(5, -10**9) would build 10**(10**9)
        raise CalcError("too many digits")
    return round(value) if digits is None else round(value, digits)


def _fraction(top: Any = 0, bottom: Any = None) -> Fraction:
    for part in (top, bottom):                             # "1e999999999" would build a huge number
        if isinstance(part, str) and (len(part) > 100 or re.search(r"[eE][-+]?\d{4,}", part)):
            raise CalcError("a number got too large")
    return Fraction(top) if bottom is None else Fraction(top, bottom)


def _join(glue: str, items: Any) -> str:
    out = list(items)
    if sum(len(i) for i in out if isinstance(i, str)) + len(glue) * len(out) > MAX_ITEMS:
        raise CalcError("a list or text got too long")
    return glue.join(out)


def _replace(text: str, old: str, new: str, count: int = -1) -> str:
    if len(text) + (text.count(old) + 1) * len(new) > MAX_ITEMS:
        raise CalcError("a list or text got too long")
    return text.replace(old, new, count)


def _fits(value: Any) -> Any:
    """Refuse what would be too long as a text, before the text is built: a list may hold the same long list many times."""
    size, todo = 0, [value]
    while todo:
        part = todo.pop()
        inside = [*part.keys(), *part.values()] if isinstance(part, dict) else part if isinstance(part, (list, tuple, set)) else ()
        size += len(part) if isinstance(part, str) else len(inside) + _bits(part) // 3
        if size > MAX_ITEMS:
            raise CalcError("a list or text got too long")
        todo.extend(inside)
    return value


def _str(value: Any = "") -> str:
    return str(_fits(value))


def _index(items: Any, part: Any, *places: int) -> int:
    """Python 3.9 writes out what it does not find, however long that is. So look first."""
    if part not in (items[places[0]:places[1] if len(places) > 1 else None] if places else items):
        raise CalcError("index() did not find the value in the list")
    return items.index(part, *places)


def _shift(left: Any, right: Any) -> Any:
    if isinstance(right, int) and right > MAX_BITS:
        raise CalcError("a number got too large")
    return operator.lshift(left, right)


def _modulo(left: Any, right: Any) -> Any:
    if isinstance(left, str):        # "%s" formatting can build huge texts
        raise CalcError("text formatting with % is not available; use an f-string")
    return operator.mod(left, right)


_BINARY: Dict[type, Callable[[Any, Any], Any]] = {
    ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: _repeat, ast.Div: operator.truediv,
    ast.FloorDiv: operator.floordiv, ast.Mod: _modulo, ast.Pow: _power, ast.BitAnd: operator.and_,
    ast.BitOr: operator.or_, ast.BitXor: operator.xor, ast.LShift: _shift, ast.RShift: operator.rshift,
}
_UNARY = {ast.UAdd: operator.pos, ast.USub: operator.neg, ast.Not: operator.not_, ast.Invert: operator.invert}
_COMPARE = {
    ast.Eq: operator.eq, ast.NotEq: operator.ne, ast.Lt: operator.lt, ast.LtE: operator.le, ast.Gt: operator.gt,
    ast.GtE: operator.ge, ast.Is: operator.is_, ast.IsNot: operator.is_not,
    ast.In: lambda a, b: operator.contains(b, a), ast.NotIn: lambda a, b: not operator.contains(b, a),
}


def _range(*args: int) -> range:
    made = range(*args)
    if len(made) > MAX_STEPS:
        raise CalcError("a loop is too long")
    return made


def _factorial(n: int) -> int:
    if n > 1500:
        raise CalcError("a number got too large")
    return math.factorial(n)


def _comb(n: int, k: int) -> int:
    if n > 20_000:
        raise CalcError("a number got too large")
    return math.comb(n, k)


def _perm(n: int, k: Optional[int] = None) -> int:
    if (n if k is None else k) > 1500 or n > 10 ** 9:
        raise CalcError("a number got too large")
    return math.perm(n, k)


def _pow(base: Any, exponent: Any, modulus: Any = None) -> Any:
    if modulus is None:
        return _power(base, exponent)
    if max(_bits(base), _bits(exponent), _bits(modulus)) > 2048:
        raise CalcError("a number got too large")
    return pow(base, exponent, modulus)


def _int(value: Any = 0, base: Any = None) -> int:
    if isinstance(value, str) and len(value) > 4000:
        raise CalcError("a number got too large")
    return int(value) if base is None else int(value, base)


_MATH = {name: getattr(math, name) for name in (
    "sqrt", "ceil", "floor", "log", "log2", "log10", "exp", "sin", "cos", "tan", "asin", "acos", "atan", "atan2",
    "hypot", "degrees", "radians", "gcd", "isqrt", "fabs", "trunc", "pi", "e", "tau", "inf", "isclose", "fsum")}
_MATH.update(factorial=_factorial, comb=_comb, perm=_perm, pow=lambda a, b: float(a) ** float(b), prod=_prod, lcm=_lcm)

def _counter(items: Any = ()) -> collections.Counter:
    if not isinstance(items, (list, tuple, set, dict, str)):
        raise CalcError("Counter needs a list")
    return collections.Counter(items)


def _default(start: Any = None) -> collections.defaultdict:
    start = {_int: int, _str: str}.get(start, start)
    if start not in (int, float, list, set, dict, str, None) and not getattr(start, "ours", False):
        raise CalcError("this kind of defaultdict is not available")
    return collections.defaultdict(start)


_MODULES: Dict[str, Dict[str, Any]] = {
    "collections": {"Counter": _counter, "defaultdict": _default},
    "math": _MATH,
    "statistics": {n: getattr(statistics, n) for n in ("mean", "median", "mode", "stdev", "pstdev", "variance", "pvariance")},
    "fractions": {"Fraction": _fraction},
    "datetime": {"date": datetime.date, "datetime": datetime.datetime, "timedelta": datetime.timedelta},
}
_FUNCTIONS: Dict[str, Any] = {
    "abs": abs, "min": min, "max": max, "sum": _sum, "round": _round, "len": len, "int": _int, "float": float,
    "str": _str, "bool": bool, "list": list, "tuple": tuple, "set": set, "dict": dict, "sorted": sorted,
    "reversed": lambda items: list(reversed(items)), "enumerate": lambda items, start=0: list(enumerate(items, start)),
    "zip": lambda *lists: list(zip(*lists)), "range": _range, "any": any, "all": all, "divmod": divmod, "pow": _pow,
    "Fraction": _fraction, "Counter": _counter, "defaultdict": _default,
}
# Methods by type. Nothing else can be reached with a dot, and no name may start with "_".
_METHODS: Dict[type, frozenset] = {
    list: frozenset("append extend insert remove pop index count sort reverse copy clear".split()),
    dict: frozenset("get keys values items pop update setdefault copy clear".split()),
    collections.Counter: frozenset(("most_common",)),
    set: frozenset("add remove discard union intersection difference symmetric_difference issubset issuperset pop update copy clear".split()),
    tuple: frozenset("index count".split()),
    str: frozenset("lower upper strip lstrip rstrip split replace startswith endswith find count isdigit isalpha join title".split()),
    int: frozenset("bit_length".split()),
    float: frozenset("is_integer".split()),
    Fraction: frozenset("limit_denominator".split()),
    datetime.date: frozenset("weekday isoweekday isoformat toordinal replace".split()),
    datetime.datetime: frozenset("weekday isoweekday isoformat toordinal replace date total_seconds".split()),
    datetime.timedelta: frozenset("total_seconds".split()),
}
_VALUES: Dict[type, frozenset] = {
    Fraction: frozenset(("numerator", "denominator")),
    datetime.date: frozenset(("year", "month", "day")),
    datetime.datetime: frozenset(("year", "month", "day", "hour", "minute", "second")),
    datetime.timedelta: frozenset(("days", "seconds")),
}
_VIEWS = (type({}.keys()), type({}.values()), type({}.items()))
_ALLOWED_TYPES = (bool, int, float, str, list, tuple, dict, set, range, Fraction, type(None), datetime.date,
                  datetime.datetime, datetime.timedelta)


class _Module:
    def __init__(self, items: Dict[str, Any]):
        self.items = items


class _Method:
    """An action of a value, such as the append of one list."""

    def __init__(self, holder: Any, action: Callable[..., Any]):
        self.holder, self.action = holder, action


class _Scope:
    """Names and values, with the place to look next."""

    def __init__(self, outer: Optional["_Scope"] = None, names: Optional[Dict[str, Any]] = None):
        self.names: Dict[str, Any] = names or {}
        self.outer = outer


class _Function:
    def __init__(self, names: List[str], defaults: List[Any], body: Any, scope: _Scope):
        self.names, self.defaults, self.body, self.scope = names, defaults, body, scope


class _Machine:
    def __init__(self) -> None:
        self.steps = 0
        self.cells = 0
        self.end = time.monotonic() + MAX_SECONDS
        self.top = self.scope = _Scope()
        self.calls = 0
        self.printed: List[str] = []
        self.depth = 0

    # -- safety -------------------------------------------------------------------------------
    def tick(self) -> None:
        self.steps += 1
        if self.steps > MAX_STEPS:
            raise CalcError("the program takes too many steps")
        if time.monotonic() > self.end:
            raise CalcError("the program takes too long")

    def made(self, value: Any) -> Any:
        """Count what the program builds, so that many medium lists cannot fill the memory either."""
        self.check(value)
        if isinstance(value, (str, list, tuple, dict, set)):
            self.cells += 1 + len(value)
        else:
            self.cells += 1 + _bits(value) // 64
        if self.cells > MAX_CELLS:
            raise CalcError("the program needs too much memory")
        return value

    @staticmethod
    def check(value: Any) -> Any:
        if isinstance(value, (int, Fraction)) and _bits(value) > MAX_BITS:
            raise CalcError("a number got too large")
        if isinstance(value, (str, list, tuple, dict, set)) and len(value) > MAX_ITEMS:
            raise CalcError("a list or text got too long")
        if isinstance(value, complex):
            raise CalcError("the result is not a real number")
        return value

    # -- names --------------------------------------------------------------------------------
    def find(self, name: str) -> Any:
        scope: Optional[_Scope] = self.scope
        while scope is not None:
            if name in scope.names:
                return scope.names[name]
            scope = scope.outer
        if name in _FUNCTIONS:
            return _FUNCTIONS[name]
        if name in _MODULES:                      # used without an import line
            return _Module(_MODULES[name])
        if name == "print":
            return self.show
        raise CalcError(f"'{name}' is not defined")

    def show(self, *values: Any, sep: str = " ", end: str = "\n") -> None:
        if len(self.printed) < 200:
            self.printed.append(_str(sep)[:20].join(_text(v)[:2000] for v in values[:100]))

    def store(self, target: ast.AST, value: Any) -> None:
        if isinstance(target, ast.Name):
            if target.id.startswith("_") and target.id != "_":
                raise CalcError("names may not start with an underscore")
            self.scope.names[target.id] = value
        elif isinstance(target, (ast.Tuple, ast.List)):
            values = list(self.items(value))
            if len(values) != len(target.elts) or any(isinstance(t, ast.Starred) for t in target.elts):
                raise CalcError("the number of names and values differs")
            for part, item in zip(target.elts, values):
                self.store(part, item)
        elif isinstance(target, ast.Subscript):
            holder = self.value(target.value)
            if not isinstance(holder, (list, dict)):
                raise CalcError("this value cannot be changed")
            holder[self.value(target.slice)] = value
            self.check(holder)
        else:
            raise CalcError("this kind of assignment is not available")

    def items(self, value: Any) -> Any:
        if not isinstance(value, (list, tuple, set, dict, str, range)):
            raise CalcError("this value cannot be looped over")
        return list(value) if not isinstance(value, range) else value

    # -- statements ---------------------------------------------------------------------------
    def block(self, body: List[ast.stmt]) -> None:
        for line in body:
            self.line(line)

    def line(self, node: ast.stmt) -> None:
        self.tick()
        if isinstance(node, ast.Expr):
            self.value(node.value)
        elif isinstance(node, ast.Assign):
            value = self.value(node.value)
            for target in node.targets:
                self.store(target, value)
        elif isinstance(node, ast.AnnAssign):
            if node.value is not None:
                self.store(node.target, self.value(node.value))
        elif isinstance(node, ast.AugAssign):
            self.store(node.target, self.binary(node.op, self.value(node.target), self.value(node.value)))
        elif isinstance(node, ast.If):
            self.block(node.body if self.value(node.test) else node.orelse)
        elif isinstance(node, (ast.For, ast.While)):
            self.loop(node)
        elif isinstance(node, ast.FunctionDef):
            self.define(node)
        elif isinstance(node, ast.Return):
            raise _Return(self.value(node.value) if node.value else None)
        elif isinstance(node, ast.Break):
            raise _Break()
        elif isinstance(node, ast.Continue):
            raise _Continue()
        elif isinstance(node, ast.Pass):
            return
        elif isinstance(node, ast.Delete):
            for target in node.targets:
                if isinstance(target, ast.Name):
                    self.scope.names.pop(target.id, None)
                elif isinstance(target, ast.Subscript) and isinstance(self.value(target.value), (list, dict)):
                    del self.value(target.value)[self.value(target.slice)]
                else:
                    raise CalcError("this value cannot be changed")
        elif isinstance(node, ast.Assert):
            if not self.value(node.test):
                raise CalcError("a check in the program failed")
        elif isinstance(node, ast.Import):
            for item in node.names:
                if item.name not in _MODULES:
                    raise CalcError(f"the module '{item.name}' is not available here")
                self.scope.names[item.asname or item.name] = _Module(_MODULES[item.name])
        elif isinstance(node, ast.ImportFrom):
            if node.module not in _MODULES:
                raise CalcError(f"the module '{node.module}' is not available here")
            for item in node.names:
                if item.name == "*":
                    self.scope.names.update(_MODULES[node.module])
                    continue
                if item.name not in _MODULES[node.module]:
                    raise CalcError(f"'{item.name}' is not available here")
                self.scope.names[item.asname or item.name] = _MODULES[node.module][item.name]
        else:
            raise CalcError(f"'{type(node).__name__}' is not available here")

    def loop(self, node: Any) -> None:
        def turn() -> bool:
            """True to go on, False to stop."""
            self.tick()
            try:
                self.block(node.body)
            except _Break:
                return False
            except _Continue:
                pass
            return True

        if isinstance(node, ast.For):
            for item in self.items(self.value(node.iter)):
                self.store(node.target, item)
                if not turn():
                    return
        else:
            while self.value(node.test):
                if not turn():
                    return
        self.block(node.orelse)

    def define(self, node: ast.FunctionDef) -> None:
        a = node.args
        if a.vararg or a.kwarg or a.kwonlyargs or node.decorator_list or getattr(a, "posonlyargs", None):
            raise CalcError("only simple functions are available here")
        self.store(ast.Name(id=node.name), _Function([x.arg for x in a.args], [self.value(d) for d in a.defaults], node.body, self.scope))

    # -- expressions --------------------------------------------------------------------------
    def value(self, node: ast.AST) -> Any:
        self.tick()
        self.depth += 1
        if self.depth > MAX_DEPTH * 4:
            raise CalcError("the program is nested too deeply")
        try:
            return self.check(self._value(node))
        finally:
            self.depth -= 1

    def _value(self, node: Any) -> Any:
        if isinstance(node, ast.Constant):
            if not isinstance(node.value, (bool, int, float, str, type(None))):
                raise CalcError("this kind of value is not available")
            return node.value
        if isinstance(node, ast.Name):
            return self.find(node.id)
        if isinstance(node, ast.BinOp):
            return self.binary(node.op, self.value(node.left), self.value(node.right))
        if isinstance(node, ast.UnaryOp):
            return _UNARY[type(node.op)](self.value(node.operand))
        if isinstance(node, ast.BoolOp):
            result: Any = None
            for part in node.values:
                result = self.value(part)
                if bool(result) != isinstance(node.op, ast.And):
                    return result
            return result
        if isinstance(node, ast.Compare):
            left = self.value(node.left)
            for op, right_node in zip(node.ops, node.comparators):
                right = self.value(right_node)
                if not _COMPARE[type(op)](left, right):
                    return False
                left = right
            return True
        if isinstance(node, ast.IfExp):
            return self.value(node.body if self.value(node.test) else node.orelse)
        if isinstance(node, ast.List):
            return self.made([self.value(e) for e in node.elts])
        if isinstance(node, ast.Tuple):
            return self.made(tuple(self.value(e) for e in node.elts))
        if isinstance(node, ast.Set):
            return self.made({self.value(e) for e in node.elts})
        if isinstance(node, ast.Dict):
            if any(k is None for k in node.keys):
                raise CalcError("** is not available here")
            return self.made({self.value(k): self.value(v) for k, v in zip(node.keys, node.values)})
        if isinstance(node, ast.Subscript):
            holder = self.value(node.value)
            if not isinstance(holder, (list, tuple, dict, str, range)):
                raise CalcError("this value has no parts")
            part = holder[self.value(node.slice)]
            return self.made(part) if isinstance(node.slice, ast.Slice) else part
        if isinstance(node, ast.Slice):
            return slice(*(self.value(p) if p else None for p in (node.lower, node.upper, node.step)))
        if node.__class__.__name__ == "Index":    # Python 3.8
            return self.value(node.value)
        if isinstance(node, (ast.ListComp, ast.SetComp, ast.GeneratorExp, ast.DictComp)):
            return self.comprehension(node)
        if isinstance(node, ast.JoinedStr):
            return self.made(_join("", (self.piece(p) for p in node.values)))
        if isinstance(node, ast.Attribute):
            return self.attribute(node)
        if isinstance(node, ast.Call):
            return self.call(node)
        if isinstance(node, ast.Lambda):
            a = node.args
            if a.vararg or a.kwarg or a.kwonlyargs:
                raise CalcError("only simple functions are available here")
            return _Function([x.arg for x in a.args], [self.value(d) for d in a.defaults], node.body, self.scope)
        raise CalcError(f"'{type(node).__name__}' is not available here")

    def piece(self, node: Any) -> str:
        if isinstance(node, ast.Constant):
            return str(node.value)
        value = self.value(node.value)
        form = self.value(node.format_spec) if node.format_spec else ""
        if len(form) > 12 or any(int(n) > 200 for n in re.findall(r"\d{1,9}", form)):
            raise CalcError("this number format is not available")
        return self.made(format(value, form) if form else _text(value))

    def binary(self, op: ast.operator, left: Any, right: Any) -> Any:
        if type(op) not in _BINARY:
            raise CalcError("this operation is not available")
        for side in (left, right):
            if not isinstance(side, _ALLOWED_TYPES):
                raise CalcError("this operation needs plain values")
        if isinstance(left, float) and isinstance(right, Fraction):
            right = float(right)
        if isinstance(right, float) and isinstance(left, Fraction):
            left = float(left)
        return self.made(_BINARY[type(op)](left, right))

    def comprehension(self, node: Any) -> Any:
        out: List[Any] = []
        before, self.scope = self.scope, _Scope(self.scope)

        def go(level: int) -> None:
            if level == len(node.generators):
                out.append((self.value(node.key), self.value(node.value)) if isinstance(node, ast.DictComp) else self.value(node.elt))
                if len(out) > MAX_ITEMS:
                    raise CalcError("a list or text got too long")
                return
            loop = node.generators[level]
            for item in self.items(self.value(loop.iter)):
                self.tick()
                self.store(loop.target, item)
                if all(self.value(test) for test in loop.ifs):
                    go(level + 1)

        try:
            go(0)
        finally:
            self.scope = before
        if isinstance(node, ast.DictComp):
            return self.made(dict(out))
        return self.made(set(out) if isinstance(node, ast.SetComp) else out)

    def attribute(self, node: ast.Attribute) -> Any:
        holder = self.value(node.value) if not isinstance(node.value, ast.Name) else self.find(node.value.id)
        name = node.attr
        if name.startswith("_"):
            raise CalcError("names may not start with an underscore")
        if isinstance(holder, _Module):
            if name not in holder.items:
                raise CalcError(f"'{name}' is not available here")
            return holder.items[name]
        if holder is datetime.date or holder is datetime.datetime:
            if name in ("fromisoformat", "fromordinal", "today", "now"):
                return getattr(holder, name)
            if name == "strptime":
                return lambda text, form: holder.strptime(_str(text)[:60], _str(form)[:40])
        if isinstance(holder, str) and name in ("join", "replace"):
            special = _join if name == "join" else _replace
            return lambda *a: special(holder, *a)
        if isinstance(holder, (list, tuple)) and name == "index":
            return _Method(holder, lambda *a: _index(holder, *a))
        for kind in type(holder).__mro__:
            if name in _VALUES.get(kind, ()):
                return getattr(holder, name)
            if name in _METHODS.get(kind, ()):
                return _Method(holder, getattr(holder, name))
        raise CalcError(f"'{name}' is not available here")

    def call(self, node: ast.Call) -> Any:
        function = self.value(node.func) if not isinstance(node.func, ast.Name) else self.find(node.func.id)
        args: List[Any] = []
        for item in node.args:
            if isinstance(item, ast.Starred):
                args.extend(self.items(self.value(item.value)))
            else:
                args.append(self.value(item))
        if any(k.arg is None for k in node.keywords):
            raise CalcError("** is not available here")
        named = {str(k.arg): self.value(k.value) for k in node.keywords}
        if isinstance(function, _Function):
            return self.run(function, args, named)
        holder = None
        if isinstance(function, _Method):
            holder, function = function.holder, function.action
        if not callable(function) or isinstance(function, _Module):
            raise CalcError("this value cannot be called")
        if callable(named.get("key")):            # sorted(lists, key=sum): the limits count for each call
            named["key"] = _Method(None, named["key"])
        result = function(*[self.outside(a) for a in args], **{k: self.outside(v) for k, v in named.items()})
        if holder is not None and isinstance(holder, (list, dict, set)):
            self.check(holder)                    # a.extend(a) returns nothing but doubles the list
            self.cells += sum(len(a) for a in args if isinstance(a, (list, tuple, dict, set, str, range)))
        if type(result) in _VIEWS:
            result = list(result)
        return self.made(result)

    def outside(self, value: Any) -> Any:
        """A function of the small language, in the form that sorted(key=...) and friends can call."""
        if isinstance(value, _Function):
            def action(*a: Any) -> Any:
                return self.run(value, list(a), {})
            action.ours = True                    # type: ignore[attr-defined]
            return action
        if isinstance(value, _Method):            # max(hours, key=hours.get)
            def method(*a: Any) -> Any:
                self.tick()
                result = value.action(*a)
                if isinstance(value.holder, (list, dict, set)):
                    self.check(value.holder)
                    self.cells += sum(len(x) for x in a if isinstance(x, (list, tuple, dict, set, str, range)))
                return self.made(result)
            method.ours = True                    # type: ignore[attr-defined]
            return method
        return value

    def run(self, function: _Function, args: List[Any], named: Dict[str, Any]) -> Any:
        self.tick()
        if self.calls >= MAX_DEPTH:
            raise CalcError("a function calls itself too many times")
        names, defaults = function.names, function.defaults
        scope = dict(zip(names[len(names) - len(defaults):], defaults)) if defaults else {}
        if len(args) > len(names) or any(k not in names for k in named):
            raise CalcError("a function got the wrong values")
        scope.update(zip(names, args))
        scope.update(named)
        if len(scope) != len(names):
            raise CalcError("a function got too few values")
        before, self.scope = self.scope, _Scope(function.scope, scope)
        self.calls += 1
        try:
            if isinstance(function.body, list):
                self.block(function.body)
                return None
            return self.value(function.body)
        except _Return as back:
            return back.value
        finally:
            self.scope = before
            self.calls -= 1


def _text(value: Any) -> str:
    """A value as text, without letting a deeply shared list print itself a million times."""
    if isinstance(value, (list, tuple, dict, set)):
        if len(value) > 2000 or any(isinstance(v, (list, tuple, dict, set)) and len(v) > 200 for v in value):
            return f"({len(value)} items)"
        if sum(1 for v in value if isinstance(v, (list, tuple, dict, set))) > 200:
            return f"({len(value)} items)"
        if any(isinstance(w, (list, tuple, dict, set)) for v in value if isinstance(v, (list, tuple, dict, set)) for w in v):
            return f"({len(value)} items)"
    return str(_fits(value)) if isinstance(value, _ALLOWED_TYPES) else "(a function)"


def _plain(result: Any) -> Any:
    """A copy of the result in plain values. Everything in it counts, on all levels: the same row may be in it many times."""
    left = MAX_ITEMS

    def key_of(key: Any, depth: int) -> Any:
        """The name of a column is there once, however many rows have it. Two names in one key, ("Lidl", "May"), become "Lidl, May"."""
        nonlocal left
        if isinstance(key, str):
            left -= len(key) // 100
            return key
        plain = copy_of(key, depth)
        return ", ".join(map(str, plain)) if isinstance(plain, list) else plain

    def copy_of(value: Any, depth: int) -> Any:
        nonlocal left
        left -= 1 + (len(value) // 100 if isinstance(value, str) else 0)
        if left < 0:
            raise CalcError("the answer is too big. It may hold the same rows many times")
        if depth > MAX_DEPTH:
            raise CalcError("the answer is nested too deeply")
        if isinstance(value, dict):
            some = list(value.items())[:2000]
            out = {key_of(k, depth + 1): copy_of(v, depth + 1) for k, v in some}
            if len(out) < len(some):
                raise CalcError("two keys of the answer are the same as text")
            return out
        if isinstance(value, (list, tuple, set)):
            return [copy_of(v, depth + 1) for v in list(value)[:2000]]
        if isinstance(value, Fraction):
            return value.numerator if value.denominator == 1 else float(value)
        if isinstance(value, (datetime.date, datetime.datetime, datetime.timedelta)):
            return str(value)
        return value
    return copy_of(result, 0)


def _reason(problem: Exception) -> str:
    """The words of an error, which may hold the value that caused it."""
    try:
        _fits(list(problem.args))
    except CalcError:
        return type(problem).__name__
    return f"{type(problem).__name__}: {problem}"[:300]


def _check_form(program: str) -> None:
    """Refuse absurdly nested text before Python's own parser sees it (it can run out of stack)."""
    depth = deepest = 0
    for letter in program:
        if letter in "([{":
            depth += 1
            deepest = max(deepest, depth)
        elif letter in ")]}":
            depth -= 1
    if deepest > 40:
        raise CalcError("the program is nested too deeply")
    joined = program.replace("\\\n", " ")
    for line in joined.split("\n"):
        if len(re.findall(r"[-+*/%~&|^<>=]|\b(?:not|and|or|if|else|lambda|in|is)\b", line)) > 300:
            raise CalcError("one line of the program is too long")
        if len(line) - len(line.lstrip()) > 200:
            raise CalcError("the program is nested too deeply")


class _Reads(ast.NodeVisitor):
    """Goes through a program in the order in which it runs: a value is worked out before it gets its name."""

    def __init__(self, names: Iterable[str]):
        self.names, self.found = set(names), False

    def visit_Assign(self, node: ast.Assign) -> None:
        for part in [node.value] + node.targets:
            self.visit(part)

    def visit_AnnAssign(self, node: ast.AnnAssign) -> None:
        for part in (node.value, node.target):
            if part:
                self.visit(part)

    def visit_For(self, node: ast.For) -> None:
        for part in [node.iter, node.target] + node.body + node.orelse:
            self.visit(part)

    def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
        inside, before = {a.arg for a in node.args.args}, self.names
        self.names = before - inside                         # total(rows): in here rows is whatever it is called with
        for part in node.body:
            self.visit(part)
        self.names = before

    def visit_Name(self, node: ast.Name) -> None:
        if node.id in self.names:
            if isinstance(node.ctx, ast.Load):
                self.found = True
            else:
                self.names.discard(node.id)                  # from here on it is something of the program's own


def reads(program: str, names: Iterable[str]) -> bool:
    """Does a program look at one of the values that are given to it, or did the model type in data of its own?"""
    look = _Reads(names)
    try:
        look.visit(ast.parse(program))
    except (SyntaxError, ValueError, RecursionError, MemoryError):
        return True                                          # run() says what is wrong with it
    return look.found


def slip_in(program: str) -> str:
    """A mistake that small models make and that gives a wrong result without any error, in words for the model, or ""."""
    try:
        body = ast.parse(program).body
    except (SyntaxError, ValueError, RecursionError, MemoryError):
        return ""                                            # run() says what is wrong with it
    text = program.encode("utf-8")                           # places are counted in bytes
    begins = [0] + [i + 1 for i, byte in enumerate(text) if byte == 10]
    for node in (n for line in body for n in ast.walk(line)):
        for part in node.values if isinstance(node, ast.BoolOp) and isinstance(node.op, ast.Or) else ():
            if isinstance(part, ast.BoolOp):
                before, behind = text[:begins[part.lineno - 1] + part.col_offset], text[begins[part.end_lineno - 1] + part.end_col_offset:]
                if not (before.rstrip().endswith(b"(") and behind.lstrip().startswith(b")")):
                    return "'and' binds stronger than 'or'. First pick the rows with a list, then use max or min with key"

    def names(node: ast.AST, kind: type) -> set:
        return {n.id for n in ast.walk(node) if isinstance(n, ast.Name) and isinstance(n.ctx, kind)}
    sets = [i for i, line in enumerate(body) if "answer" in names(line, ast.Store)]
    if sets and any(isinstance(line, (ast.For, ast.While)) and "answer" not in names(line, ast.Load) and names(line, ast.Store) & names(body[sets[-1]], ast.Load) for line in body[sets[-1] + 1:]):
        return "answer is set before the loop. Set it in the last line"
    return ""


def words_compared(program: str) -> List[str]:
    """The texts with which a program compares something: "toys" in `r["kind"] == "toys"`."""
    try:
        tree = ast.parse(program)
    except (SyntaxError, ValueError, RecursionError, MemoryError):
        return []
    sides = [side for n in ast.walk(tree) if isinstance(n, ast.Compare) and all(isinstance(op, (ast.Eq, ast.NotEq, ast.In, ast.NotIn)) for op in n.ops) for side in [n.left] + n.comparators]
    sides += [e for side in sides if isinstance(side, (ast.List, ast.Tuple, ast.Set)) for e in side.elts]
    return list(dict.fromkeys(s.value for s in sides if isinstance(s, ast.Constant) and isinstance(s.value, str)))


def without_copy(program: str, name: str) -> str:
    """The program without a list of its own under the name of the given one: `rows = [...]` in front of good steps."""
    try:
        body = ast.parse(program).body
    except (SyntaxError, ValueError, RecursionError, MemoryError):
        return program
    lines = program.split("\n")
    for node in body:
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            continue
        target = node.targets[0] if isinstance(node, ast.Assign) and len(node.targets) == 1 else node.target if isinstance(node, ast.AnnAssign) else None
        own = isinstance(target, ast.Name) and target.id == name and isinstance(node.value, ast.List) and bool(node.value.elts)
        if own and all(isinstance(e, (ast.Dict, ast.Constant)) for e in node.value.elts):
            rest = "\n".join(lines[:node.lineno - 1] + lines[node.end_lineno:])
            return rest if reads(rest, [name]) else program
        if any(isinstance(n, ast.Name) and n.id == name for n in ast.walk(node)):
            break
    return program


def run(program: str, answer: str = "answer", given: Optional[Dict[str, Any]] = None) -> Tuple[Any, List[str]]:
    """Work out a program. Returns (the value of `answer`, lines it printed).

    Without a variable called `answer`, the last line's value counts, then the last printed line.
    `given` holds names the program may use, for example the rows of a table; it works on a copy.
    """
    if len(program) > MAX_TEXT:
        raise CalcError("the program is too long")
    _check_form(program)
    try:
        tree = ast.parse(program)
    except (SyntaxError, ValueError, RecursionError, MemoryError) as problem:
        raise CalcError(f"the program has a mistake in its form: {getattr(problem, 'msg', problem)}") from None
    machine = _Machine()
    machine.top.names.update(copy.deepcopy(given or {}))
    last: Any = None
    try:
        for index, node in enumerate(tree.body):
            if index == len(tree.body) - 1 and isinstance(node, ast.Expr):
                last = machine.value(node.value)
            else:
                machine.line(node)
    except CalcError:
        raise
    except (_Break, _Continue, _Return):
        raise CalcError("a 'break', 'continue' or 'return' is in the wrong place") from None
    except ZeroDivisionError:
        raise CalcError("the program divides by zero") from None
    except RecursionError:
        raise CalcError("the program is nested too deeply") from None
    except MemoryError:
        raise CalcError("the program needs too much memory") from None
    except Exception as problem:                  # wrong types, missing keys and so on
        raise CalcError(f"the program stopped: {_reason(problem)}") from None
    result = machine.top.names.get(answer, last)
    if result is None and machine.printed:
        result = machine.printed[-1]
    if not isinstance(result, _ALLOWED_TYPES):
        raise CalcError("the program gives no plain result")
    return _plain(result), machine.printed


def to_number(value: Any) -> Optional[float]:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float, Fraction)):
        try:
            number = float(value)
        except OverflowError:
            return None
        return number if math.isfinite(number) else None
    text = str(value)[:400].replace("\u2212", "-").replace("\u2013", "-")
    text = re.sub(r"[,\s$€£%]|(?<=\d)(?:st|nd|rd|th)\b", "", text).rstrip(".")
    try:
        number = float(text)
        return number if math.isfinite(number) else None
    except ValueError:
        pass
    ratio = re.fullmatch(r"(-?\d+)/(\d+)", text)
    if ratio and int(ratio.group(2)):
        return int(ratio.group(1)) / int(ratio.group(2))
    return None
