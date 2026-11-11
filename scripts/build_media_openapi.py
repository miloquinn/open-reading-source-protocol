"""Build OEP-0006 OpenAPI components from the canonical media JSON Schema."""

import json
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
NAMES = {
    "HttpUrl": "MediaHttpUrl",
    "Headers": "MediaHeaders",
    "Image": "MediaImage",
    "Audio": "MediaAudio",
    "ImageContent": "ImageChapterContent",
    "AudioContent": "AudioChapterContent",
}

COVER_SCHEMA = {
    "type": "object",
    "description": (
        "An anonymous-fetchable cover image. Clients prefer cover over coverUrl "
        "and treat a cover failure as a display fallback, not a metadata failure."
    ),
    "additionalProperties": True,
    "required": ["url"],
    "properties": {
        "url": {
            "type": "string",
            "format": "uri",
            "pattern": "^https?://",
            "description": (
                "Absolute HTTP(S) image URL, directly fetchable with an anonymous "
                "GET without Cookie or Authorization credentials."
            ),
        },
        "type": {
            "type": "string",
            "pattern": "^image/[A-Za-z0-9][A-Za-z0-9!#$&^_.+-]*$",
            "description": (
                "Image media type; when present, it must agree with the media type "
                "portion of the response Content-Type, ignoring optional parameters."
            ),
        },
        "width": {
            "type": "integer",
            "minimum": 1,
            "description": "Positive image width in pixels when present.",
        },
        "height": {
            "type": "integer",
            "minimum": 1,
            "description": "Positive image height in pixels when present.",
        },
    },
}


def components():
    definitions = json.loads(
        (ROOT / "schemas/media-reading.schema.json").read_text(encoding="utf-8")
    )["$defs"]
    result = {}
    for name, definition in definitions.items():
        encoded = json.dumps(definition)
        for old, new in NAMES.items():
            encoded = encoded.replace(f'#/$defs/{old}"', f'#/components/schemas/{new}"')
        result[NAMES[name]] = json.loads(encoded)
    return result


def main():
    path = ROOT / "openapi.yaml"
    api = yaml.safe_load(path.read_text(encoding="utf-8"))
    schemas = api["components"]["schemas"]
    if "TextChapterContent" not in schemas:
        schemas["TextChapterContent"] = schemas["ChapterContent"]
    schemas.update(components())
    schemas["ChapterContent"] = {
        "description": "Core text, or explicitly advertised OEP-0006 media representations.",
        "oneOf": [
            {"$ref": "#/components/schemas/" + name}
            for name in (
                "TextChapterContent",
                "ImageChapterContent",
                "AudioChapterContent",
            )
        ],
    }
    schemas["Cover"] = COVER_SCHEMA
    schemas["Book"]["properties"].update(
        cover={"$ref": "#/components/schemas/Cover"},
        mediaKind={
            "type": "string",
            "minLength": 1,
            "maxLength": 64,
            "description": "Known values: text, image-sequence, remote-audio, unknown. Unrecognized values map to unknown.",
        },
        type={
            "type": "integer",
            "description": "Optional legacy reader bridge: text 8, image sequence 64, remote audio 32.",
        },
    )
    api["info"]["description"] = (
        "ORSP 1.6 candidate: Core Reading, Discovery and Rankings, "
        "with optional OEP-0006 image/audio representations and OEP-0008 covers. "
        "EPUB and chapter updates have separate companion OpenAPI documents."
    )
    path.write_text(
        yaml.safe_dump(api, sort_keys=False, allow_unicode=True), encoding="utf-8"
    )


if __name__ == "__main__":
    main()
