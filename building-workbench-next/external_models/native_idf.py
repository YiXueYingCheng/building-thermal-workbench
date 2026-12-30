"""Small, inert IDF and epJSON conversion layer for an installed EnergyPlus 26.2.

Both paths validate each field against the hash-verified local input dictionary.
There is no executable discovery, input-file resolution or template execution.
The ordinary building adapter validates the remaining model-level restrictions.
"""
from __future__ import annotations

import hashlib
import json
import math
import re
import threading
from collections import Counter
from pathlib import Path
from . import g59b_model as read
from .catalog import registered_file

_SCHEMA_LOCK = threading.Lock()
_SCHEMA = (None, None)


def schema_for(runtime):
    """Only the registered dictionary may be opened. Re-verify even on a warm cache."""
    global _SCHEMA
    try:
        path = Path(runtime['executable']).with_name('Energy+.schema.epJSON')
        expected = runtime['engine_files'][str(path)]
        if not path.is_absolute() or not re.fullmatch('[0-9a-f]{64}', expected):
            raise ValueError
        raw = registered_file(path).small()
    except (OSError, TypeError, KeyError, ValueError) as err:
        raise ValueError('请先登记本机引擎并核对其输入字段表。') from err
    if hashlib.sha256(raw).hexdigest() != expected:
        raise ValueError('本机引擎字段表和登记内容不一致，请先重新核对。')
    with _SCHEMA_LOCK:
        if _SCHEMA[0] != expected:
            defs = json.loads(raw)['properties']
            if 'solar_absorptance_inside_face' not in props(defs['Material']):
                raise ValueError('登记的字段表缺少 26.2 材料背面吸收率。')
            _SCHEMA = (expected, defs)
        return _SCHEMA[1]


def props(definition):
    return next(iter(definition['patternProperties'].values()))['properties']


def _simple_name(value, context):
    if not isinstance(value, str) or not value.strip() or value != value.strip():
        raise ValueError(f'{context} 对象没有可唯一识别的名称，或名称首尾有空格。')
    if re.search(r'[\x00-\x1f\x7f]', value) or value.casefold() in {'__proto__', 'prototype', 'constructor'}:
        raise ValueError(f'{context} 的名称不能在当前编辑器内安全引用。')
    return value


def _to_numeric(value, key):
    if value.casefold() in ('autosize', 'autocalculate'):
        return value.capitalize()
    try:
        x = float(value)
    except ValueError as e:
        if key == 'field':
            return value
        raise ValueError(f'{key} 不是可识别的数值。') from e
    if not math.isfinite(x):
        raise ValueError(f'{key} 包含无法表示的数值。')
    return int(x) if x.is_integer() and abs(x) < 2**53 else x


def _attributes(names, row, info):
    return {key: _to_numeric(raw, key) if info[key]['field_type'] == 'n' or key == 'field' else raw
            for key, raw in zip(names, row) if raw != ''}


def from_rows(rows, defs):
    types = {k.casefold(): k for k in defs}
    model = {}
    for row in rows:
        k = types.get(row[0].casefold())
        if not k:
            raise ValueError('未识别的 IDF 类型 ' + row[0][:72] + '，原件保留。')
        d = defs[k]
        legacy = d['legacy_idd']
        fields, info, values = legacy['fields'], legacy['field_info'], row[1:]
        item = _attributes(fields, values, info)
        group = model.setdefault(k, {})
        if 'name' in d:
            if not fields or fields[0] != 'name':
                raise ValueError(k + ' 的对象名称字段尚未识别。')
            label = _simple_name(item.pop('name', None), k)
        else:
            label = f'{k} {len(group)+1}'
        if label in group:
            raise ValueError(k + ' 同名对象无法唯一转换。')
        remaining = values[len(fields):]
        if any(remaining):
            ext, name = legacy.get('extensibles'), legacy.get('extension')
            if not name or not ext:
                raise ValueError(k + ' 存在未匹配的尾部字段，请核对输入版本。')
            items = []
            for start in range(0, len(remaining), len(ext)):
                block = _attributes(ext, remaining[start:start+len(ext)], info)
                if not block:
                    if any(remaining[start+len(ext):]):
                        raise ValueError(k + ' 在非空扩展字段前含空组，不能安全跳过。')
                    break
                items.append(block)
            item[name] = items
        group[label] = item
    return model


def _attributes_checked(item, definition, label, edits, kind):
    if not isinstance(item, dict):
        raise ValueError(label + ' 必须是字段对象。')
    keys = definition['properties']
    missing = set(definition.get('required', [])) - item.keys()
    extra = item.keys() - keys.keys()
    if missing:
        raise ValueError(label + ' 缺少必填项 ' + '、'.join(sorted(missing)[:3]))
    if extra:
        raise ValueError(label + ' 有未识别的字段 ' + '、'.join(sorted(extra)[:3])[:105])
    for key, value in item.items():
        spec = keys[key]
        field = label + ' · ' + key
        if spec.get('type') == 'array':
            if not isinstance(value, list) or not spec.get('minItems', 0) <= len(value) <= spec.get('maxItems', math.inf):
                raise ValueError(field + ' 的条数与字段表不符。')
            for index, row in enumerate(value, 1):
                _attributes_checked(row, spec['items'], f'{field} {index}', edits, kind)
            continue
        for option in spec.get('anyOf', [spec]):
            typ = option.get('type')
            if typ == 'string' and isinstance(value, str):
                if '\0' in value or any(ch in value for ch in '\r\n'):
                    raise ValueError(field + ' 含控制字符。')
                choices = option.get('enum', [])
                if choices and value not in choices:
                    matching = [v for v in choices if isinstance(v, str) and v.casefold() == value.casefold()]
                    if len(matching) != 1:
                        continue
                    edits[kind] += 1
                    item[key] = matching[0]
                break
            if typ in ('number', 'integer') and type(value) in (int, float) and math.isfinite(value):
                if typ == 'integer' and not float(value).is_integer():
                    continue
                if (value < option.get('minimum', -math.inf) or value > option.get('maximum', math.inf)
                        or value <= option.get('exclusiveMinimum', -math.inf)
                        or value >= option.get('exclusiveMaximum', math.inf)):
                    continue
                if typ == 'integer':
                    item[key] = int(value)
                break
        else:
            raise ValueError(field + ' 的取值与本机引擎字段表不符。')


def validate(model, defs):
    """Check the schema subset used by the explicitly supported object types."""
    edits = Counter()
    for kind, group in model.items():
        if kind not in defs:
            raise ValueError('字段表中没有 ' + kind[:48] + '。')
        definition = defs[kind]
        body = next(iter(definition['patternProperties'].values()))
        if not isinstance(group, dict) or not definition.get('minProperties', 0) <= len(group) <= definition.get('maxProperties', math.inf):
            raise ValueError(kind + ' 的对象数与字段表不符。')
        seen = set()
        for name, item in group.items():
            if 'name' in definition:
                _simple_name(name, kind)
            key = name.casefold()
            if key in seen:
                raise ValueError(kind + ' 存在同名或仅大小写不同的对象。')
            seen.add(key)
            _attributes_checked(item, body, kind + ' ' + name[:50], edits, kind)
    return dict(edits)


def parse(data, filename, defs, allowed):
    text, fmt = read._text(data, filename)
    if fmt == 'IDF':
        errors = []
        rows = [fields for fields, _ in read._idf_rows(text, errors.append)]
        if errors:
            raise ValueError('IDF 不能完整转换。' + errors[0])
        allowed([row[0] for row in rows], fmt, rows)
        model = from_rows(rows, defs)
    else:
        try:
            obj = json.loads(text, object_pairs_hook=read._unique, parse_constant=read._reject, parse_float=read._float)
        except (json.JSONDecodeError, RecursionError) as err:
            raise ValueError('epJSON 文件格式或嵌套层数无法识别。') from err
        if not isinstance(obj, dict):
            raise ValueError('epJSON 顶层应为模型对象。')
        allowed(obj.keys(), fmt, obj)
        names = {k.casefold(): k for k in defs}
        model = {names[k.casefold()]: v for k, v in obj.items()}
        if len(model) != len(obj):
            raise ValueError('epJSON 中有重复的对象类型。')
    return model, fmt, validate(model, defs)

