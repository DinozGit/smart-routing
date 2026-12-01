"""
SmartRouter — точечное редактирование config.yaml.

Админка управляет только блоками ``providers``, ``budgets`` и ``currency``.
Полный ``yaml.dump`` затирал комментарии, порядок ключей и форматирование
остального файла. Этот модуль правит файл как текст: заменяет/дополняет
только нужные блоки, а всё остальное (включая пример override'ов в
``models:``) остаётся байт-в-байт.

Модуль не импортирует ничего из ``app`` — это чистые текстовые функции без
побочных эффектов и без I/O. Переводы строк сохраняются: если исходник был
CRLF, результат тоже CRLF.
"""

from __future__ import annotations

import re

import yaml


def _detect_newline(text: str) -> str:
    """Определяет стиль переводов строк исходника."""
    return "\r\n" if "\r\n" in text else "\n"


def _to_lf(text: str) -> str:
    """Нормализует переводы строк к LF для внутренней обработки."""
    return text.replace("\r\n", "\n").replace("\r", "\n")


def _from_lf(text: str, newline: str) -> str:
    """Возвращает LF-текст в исходном стиле переводов строк."""
    if newline == "\n":
        return text
    return text.replace("\n", newline)


def _find_top_key(lines: list[str], key: str) -> int | None:
    """Индекс строки top-level ключа ``key:`` (колонка 0) или None."""
    prefix = key + ":"
    for i, line in enumerate(lines):
        if line.startswith(prefix):
            return i
    return None


def _find_block_end(lines: list[str], start: int) -> int:
    """Индекс следующего top-level ключа после ``start`` (или len(lines))."""
    for i in range(start + 1, len(lines)):
        line = lines[i]
        if not line:
            continue
        if line[0].isspace() or line.startswith("#"):
            continue
        return i
    return len(lines)


def _render_block(key: str, value: dict) -> list[str]:
    """
    Рендерит блок ``key`` через yaml.dump с отступом 2, без хвостового \\n.

    ``sort_keys=False`` — порядок ключей берётся из самого dict (порядок
    загрузки из файла + добавления в админке), чтобы сохранение не
    пересортировывало ``providers:`` и не создавало шум в диффе.
    """
    dumped = yaml.dump(
        {key: value},
        default_flow_style=False,
        allow_unicode=True,
        sort_keys=False,
        indent=2,
    )
    return dumped.rstrip("\n").split("\n")


def _dump_scalar(value) -> str:
    """Однострочное YAML-представление скаляра (без маркера конца документа)."""
    dumped = yaml.dump(
        {"_k": value},
        default_flow_style=False,
        allow_unicode=True,
        sort_keys=True,
        indent=2,
    )
    first = dumped.split("\n", 1)[0]
    prefix = "_k:"
    if first.startswith(prefix):
        return first[len(prefix):].strip()
    return str(value)


def _update_comment_number(comment: str, new_value: str) -> str:
    """
    Обновляет число в trailing-комментарии вида ``# 1 USD = 83.0415 ₽ ...``,
    чтобы он не стал враньём. Если шаблона нет — комментарий не трогаем.
    """
    return re.sub(
        r"(=\s*)[0-9]+(?:\.[0-9]+)?",
        lambda m: m.group(1) + new_value,
        comment,
        count=1,
    )


def replace_block(text: str, key: str, value: dict) -> str:
    """
    Заменяет top-level блок ``key:`` на сериализованный ``value``.

    Границы блока: от строки ``^key:`` до следующего top-level ключа
    (непустой символ в колонке 0, не комментарий) или до конца файла.
    Если блока нет — добавляет его в конец через :func:`append_block`.
    """
    newline = _detect_newline(text)
    lf = _to_lf(text)
    lines = lf.split("\n")

    start = _find_top_key(lines, key)
    if start is None:
        return append_block(text, key, value)

    end = _find_block_end(lines, start)

    # Сохраняем пустые строки-разделители в конце заменяемого региона,
    # чтобы не склеить блок со следующим ключом.
    trailing: list[str] = []
    j = end - 1
    while j > start and lines[j].strip() == "":
        trailing.append("")
        j -= 1

    rendered = _render_block(key, value)
    new_lines = lines[:start] + rendered + trailing + lines[end:]
    return _from_lf("\n".join(new_lines), newline)


def replace_scalar(text: str, block: str, key: str, value) -> str:
    """
    Внутри блока ``block:`` заменяет значение ``key:``, сохраняя отступ.

    Если на строке есть trailing-комментарий с курсом — обновляет число в нём.
    Если ключа в блоке нет — вставляет его в конец блока (отступ 2).
    Если блока нет — добавляет блок ``block`` с единственным ключом.
    """
    newline = _detect_newline(text)
    lf = _to_lf(text)
    lines = lf.split("\n")

    bstart = _find_top_key(lines, block)
    if bstart is None:
        return append_block(text, block, {key: value})

    bend = _find_block_end(lines, bstart)
    key_re = re.compile(r"^(\s+)" + re.escape(key) + r":(\s|$)")

    target = None
    for i in range(bstart + 1, bend):
        if key_re.match(lines[i]):
            target = i
            break

    scalar = _dump_scalar(value)

    if target is None:
        # Ключа нет — вставляем перед хвостовыми пустыми строками блока.
        insert_at = bend
        j = bend - 1
        while j > bstart and lines[j].strip() == "":
            insert_at = j
            j -= 1
        lines.insert(insert_at, f"  {key}: {scalar}")
        return _from_lf("\n".join(lines), newline)

    line = lines[target]
    indent = line[: len(line) - len(line.lstrip())]
    after = line[len(indent) + len(key) + 1:]  # всё после "key:"

    if "#" in after:
        idx = after.index("#")
        before, comment = after[:idx], after[idx:]
        lead = before[: len(before) - len(before.lstrip())] or " "
        gap = before[len(before.rstrip()):]
        comment = _update_comment_number(comment, scalar)
        new_line = f"{indent}{key}:{lead}{scalar}{gap}{comment}"
    else:
        lead = after[: len(after) - len(after.lstrip())] or " "
        new_line = f"{indent}{key}:{lead}{scalar}"

    lines[target] = new_line
    return _from_lf("\n".join(lines), newline)


def append_block(text: str, key: str, value: dict) -> str:
    """
    Добавляет блок ``key`` в конец файла (с пустой строкой-разделителем),
    если его ещё нет. Если блок уже присутствует — возвращает текст без изменений.
    """
    newline = _detect_newline(text)
    lf = _to_lf(text)

    if _find_top_key(lf.split("\n"), key) is not None:
        return text

    rendered = _render_block(key, value)
    body = "\n".join(rendered)

    if lf == "":
        out = body + "\n"
    else:
        out = lf.rstrip("\n") + "\n\n" + body + "\n"
    return _from_lf(out, newline)


def render_config_text(
    original: str,
    providers: dict,
    budgets: dict | None,
    currency: dict,
) -> str:
    """
    Собирает итоговый текст config.yaml.

    Правит только управляемые админкой блоки:
    - ``providers`` — заменяется целиком;
    - ``budgets`` — заменяется, если задан (``None`` → не трогаем);
    - ``currency.base`` / ``currency.usd_rate`` — точечно, с обновлением
      числа в комментарии-курсе.

    Отсутствующие блоки добавляются в конец. Всё остальное сохраняется.
    """
    text = original

    text = replace_block(text, "providers", providers)

    if budgets is not None:
        text = replace_block(text, "budgets", budgets)

    currency_block = {
        k: currency[k] for k in ("base", "usd_rate") if k in currency
    }
    if _find_top_key(_to_lf(text).split("\n"), "currency") is not None:
        if "base" in currency:
            text = replace_scalar(text, "currency", "base", currency["base"])
        if "usd_rate" in currency:
            text = replace_scalar(text, "currency", "usd_rate", currency["usd_rate"])
    elif currency_block:
        text = append_block(text, "currency", currency_block)

    return text
