"""Повторяем арифметику из комментариев отчёта, не исполняя код из Markdown."""

import ast
import operator
import re
from decimal import Decimal, ROUND_HALF_UP, localcontext


OPS = {ast.Add: operator.add, ast.Sub: operator.sub,
       ast.Mult: operator.mul, ast.Div: operator.truediv}
CALC = re.compile(r"<!-- calc ([^=]+?) = (-?\d+(?:\.\d+)?) ([^<>]+?) -->")
GROUPING = re.compile(r"(?<=\d)[ \u00a0\u202f](?=\d{3}(?!\d))")
DECREASE = re.compile(r"(?:снижение|сокращение|уменьшение|снизил(?:ся|ась|ось|ись)|упал(?:а|о|и)?)"
                      r"(?: [а-яё-]+){0,3} на\s*$", re.I)


def plain(text):
    visible = re.sub(r"<!--.*?-->", "", text).replace("**", "").replace("−", "-")
    return GROUPING.sub("", visible)


def displayed_values(visible, unit):
    pattern = rf"(?<![\d.,+-])([+-]?\d+(?:[.,]\d+)?)\s*{re.escape(unit)}(?!\w)"
    for match in re.finditer(pattern, visible):
        raw = match[1]
        value = Decimal(raw.replace(",", "."))
        if raw[0].isdigit() and DECREASE.search(visible[:match.start()]):
            # «Снижение на 20%» может обозначать модуль либо подписанное изменение.
            yield -value
        yield value


def calculate(formula):
    if len(formula) > 400 or not re.fullmatch(r"[0-9.()+*/ -]+", formula):
        raise ValueError("Разрешены только числа, скобки и + - * /")

    def value(node):
        if isinstance(node, ast.Constant) and type(node.value) in (int, float):
            return Decimal(ast.get_source_segment(formula, node))
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.USub, ast.UAdd)):
            return -value(node.operand) if isinstance(node.op, ast.USub) else value(node.operand)
        if isinstance(node, ast.BinOp) and type(node.op) in OPS:
            return OPS[type(node.op)](value(node.left), value(node.right))
        raise ValueError("Неизвестная операция в формуле")

    return value(ast.parse(formula, mode="eval").body)


def verify(line):
    """Проверяем результат с точностью автора и его присутствие в видимом тексте."""
    visible = plain(line)
    matches = list(CALC.finditer(line))
    if len(re.findall(r"<!--\s*calc\b", line)) != len(matches):
        raise ValueError("Ожидается <!-- calc формула = число единица -->")
    for match in matches:
        formula, number, unit = match.groups()
        try:
            with localcontext() as ctx:
                ctx.prec = 50
                expected = Decimal(number)
                raw = calculate(formula)
                actual = raw.quantize(expected, rounding=ROUND_HALF_UP)
                displayed = displayed_values(visible, unit)
                matches_text = any(n == expected and raw.quantize(n, rounding=ROUND_HALF_UP) == n
                                   for n in displayed)
        except (ArithmeticError, SyntaxError, ValueError) as error:
            raise ValueError(f"Нельзя пересчитать {formula}") from error
        if actual != expected:
            raise ValueError(f"{formula} даёт {actual}, в отчёте {expected}")
        if not matches_text:
            raise ValueError(f"В тексте нет результата {number} {unit}. Сверьте знак, единицу и округление")
