"""Message catalog and protobuf envelopes for the public BENI SDK."""

import json
import math
from pathlib import Path
import re

from google.protobuf import descriptor_pb2, message_factory

CATALOG = json.loads(Path(__file__).with_name("catalog.json").read_text())
TOPICS = {entry["key"]: entry for entry in CATALOG["entries"]}
F = descriptor_pb2.FieldDescriptorProto
INT_TYPES = {
    "u8": (F.TYPE_UINT32, 0, 255),
    "u16": (F.TYPE_UINT32, 0, 65535),
    "u32": (F.TYPE_UINT32, 0, 2**32 - 1),
    "u64": (F.TYPE_UINT64, 0, 2**64 - 1),
    "i8": (F.TYPE_SINT32, -128, 127),
    "i16": (F.TYPE_SINT32, -32768, 32767),
    "i32": (F.TYPE_SINT32, -(2**31), 2**31 - 1),
}
HEADERLESS = {"device/status/robot/status", "device/status/scheduler/status", "device/status/pmu/osd_status"}


def field_type(value):
    name, _, size = value.partition(" [")
    return name, (int(size[:-1]) if size else None)


def message_schema():
    schema = descriptor_pb2.FileDescriptorProto(
        name="beni_panel.proto", package="beni", syntax="proto2"
    )

    def message(name, fields):
        descriptor = schema.message_type.add(name=name)
        for row in fields:
            kind, count = field_type(row["type"])
            field = descriptor.field.add(name=row["name"], number=row["tag"], label=F.LABEL_OPTIONAL)
            if kind in CATALOG["types"] or kind.startswith(("Body", "Header")):
                field.type = F.TYPE_MESSAGE
                field.type_name = ".beni." + kind
            elif kind == "bytes" or (kind == "u8" and count):
                field.type = F.TYPE_BYTES
            elif kind == "text":
                field.type = F.TYPE_STRING
            elif kind == "f32":
                field.type = F.TYPE_FLOAT
            elif kind == "bool":
                field.type = F.TYPE_BOOL
            else:
                field.type = INT_TYPES.get(kind, INT_TYPES["u32"])[0]
            if count and field.type != F.TYPE_BYTES:
                field.label = F.LABEL_REPEATED
                if field.type != F.TYPE_MESSAGE:
                    field.options.packed = True

    message("Header", [{"name": "seq_num", "type": "u32", "tag": 1}])
    for name, fields in CATALOG["types"].items():
        message(name, fields)
    names = {}
    for index, entry in enumerate(CATALOG["entries"]):
        name = f"Envelope{index}"
        body = f"Body{index}"
        message(body, entry["fields"])
        message(name, [
            {"name": "header", "type": "Header", "tag": 1},
            {"name": "data", "type": body, "tag": 2},
        ])
        names[entry["key"]] = "beni." + name
    classes = message_factory.GetMessages([schema])
    return {key: classes[name] for key, name in names.items()}


MESSAGES = message_schema()


def parse_bytes(raw):
    if isinstance(raw, bytes):
        return raw
    if isinstance(raw, str):
        if raw.startswith("text:"):
            return raw[5:].encode()
        return bytes.fromhex(raw.removeprefix("0x").replace(":", "").replace("-", ""))
    return bytes(raw)


def fill(message, fields, values):
    for field in fields:
        name = field["name"]
        if name not in values:
            continue
        kind, size = field_type(field["type"])
        raw = values[name]
        if kind == "bytes" or (kind == "u8" and size):
            value = parse_bytes(raw)
            if size and len(value) > size:
                raise ValueError(f"{name} 最多 {size} 字节")
        elif kind == "text":
            value = str(raw)
        elif kind == "bool":
            if raw not in (True, False, "true", "false", "0", "1"):
                raise ValueError(f"{name} 需要布尔值")
            value = raw in (True, "true", "1")
        elif kind == "f32":
            if size:
                if not isinstance(raw, (list, tuple)) or len(raw) > size:
                    raise ValueError(f"{name} 最多 {size} 项")
                values_float = [float(item) for item in raw]
                if not all(map(math.isfinite, values_float)):
                    raise ValueError(f"{name} 需要有限数值")
                getattr(message, name).extend(values_float)
                continue
            value = float(raw)
            if not math.isfinite(value):
                raise ValueError(f"{name} 需要有限数值")
        elif kind in CATALOG["types"]:
            if size:
                if len(raw) > size:
                    raise ValueError(f"{name} 最多 {size} 项")
                for item in raw:
                    fill(getattr(message, name).add(), CATALOG["types"][kind], item)
            else:
                fill(getattr(message, name), CATALOG["types"][kind], raw)
            continue
        else:
            _, low, high = INT_TYPES.get(kind, INT_TYPES["u32"])

            def checked(item):
                number = int(item, 16 if item.lower().startswith("0x") else 10) if isinstance(item, str) else int(item)
                if not low <= number <= high or isinstance(item, float) and item != number:
                    raise ValueError(f"{name} 超出 {kind} 范围")
                return number

            if size:
                if not isinstance(raw, (tuple, list)) or len(raw) > size:
                    raise ValueError(f"{name} 需要一个最多 {size} 项的数组")
                getattr(message, name).extend(checked(item) for item in raw)
                continue
            value = checked(raw)
        setattr(message, name, value)


def encode(key, sequence, values):
    entry = TOPICS[key]
    message = MESSAGES[key]()
    if entry["header"] and key not in HEADERLESS:
        message.header.seq_num = sequence
    message.data.SetInParent()
    fill(message.data, entry["fields"], values)
    return message.SerializeToString()


def plain(message):
    result = {}
    for field, value in message.ListFields():
        def convert(item):
            if field.type == F.TYPE_MESSAGE:
                return plain(item)
            if isinstance(item, bytes):
                return item.hex()
            if field.type == F.TYPE_UINT64:
                return str(item)
            if isinstance(item, float) and not math.isfinite(item):
                return str(item)
            return item
        repeated = field.is_repeated
        result[field.name] = [convert(item) for item in value] if repeated else convert(value)
    return result


def decode(key, payload):
    message = MESSAGES[key].FromString(payload)
    if not message.HasField("data"):
        raise ValueError("回包缺少 data")
    data = plain(message.data)
    for name in ("psk", "psk_len", "recent_psk", "recent_psk_len"):
        if name in data:
            data[name] = "已隐藏"
    return message.header.seq_num, data
