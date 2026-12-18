"""Write LuCI LMO catalogs for the singular entries in the bundled Chinese POs."""
import ast
import struct


def key_hash(data):
    """SuperFastHash as used for LuCI translation keys."""
    mask = 0xffffffff
    value = len(data)
    end = len(data) & ~3
    for first, second in struct.iter_unpack("<HH", data[:end]):
        value = (value + first) & mask
        value = ((value << 16) ^ (second << 11) ^ value) & mask
        value = (value + (value >> 11)) & mask
    tail = data[end:]
    if len(tail) >= 2:
        value = (value + int.from_bytes(tail[:2], "little")) & mask
    if len(tail) == 3:
        value = (value ^ (value << 16) ^ (int.from_bytes(tail[2:], signed=True) << 18)) & mask
        value = (value + (value >> 11)) & mask
    elif len(tail) == 2:
        value = (value ^ (value << 11)) & mask
        value = (value + (value >> 17)) & mask
    elif tail:
        value = (value + int.from_bytes(tail, signed=True)) & mask
        value = (value ^ (value << 10)) & mask
        value = (value + (value >> 1)) & mask
    for left, right in ((3, 5), (4, 17), (25, 6)):
        value = (value ^ (value << left)) & mask
        value = (value + (value >> right)) & mask
    return value


def write_catalog(text, target):
    messages = {}
    entry = {}
    for line in [*text.splitlines(), "msgid \"\""]:
        line = line.strip()
        if line.startswith("msgid "):
            if entry.get("msgid") and entry.get("msgstr"):
                messages[entry["msgid"]] = entry["msgstr"]
            entry = {}
        if not line or line.startswith("#"):
            continue
        if not line.startswith('"'):
            field, line = line.split(" ", 1)
            if field not in {"msgid", "msgstr"}:
                raise ValueError(f"Use po2lmo for catalogs containing {field}")
            entry[field] = ""
        entry[field] += ast.literal_eval(line)
    data = bytearray()
    index = []
    for key, translation in messages.items():
        if key == translation:
            continue
        value = translation.encode()
        index.append((key_hash(key.encode()), 1, len(data), len(value)))
        data.extend(value)
        data.extend(bytes(-len(value) % 4))
    offset = len(data)
    for row in sorted(index):
        data.extend(struct.pack(">4I", *row))
    target.write_bytes(data + struct.pack(">I", offset))
