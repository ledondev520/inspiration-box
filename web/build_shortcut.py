#!/usr/bin/env python3
"""Build and sign the owner-only iOS Shortcut (.shortcut) for 1-tap VIP feeding into Inspiration Box."""

from __future__ import annotations

import os
import plistlib
import subprocess
import sys
import tempfile
import uuid
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
DEFAULT_OUT = BASE_DIR / "private" / "feed-inspiration-box.shortcut"
DEFAULT_ENDPOINT = "https://box.34-146-250-18.sslip.io:8443/box/api/spark/quick"


def _fetch_sync_token() -> str:
    tok = os.environ.get("BOX_SYNC_TOKEN", "").strip()
    if tok:
        return tok
    res = subprocess.run(
        [
            "ssh",
            "box-vps",
            "python3 -c \"from pathlib import Path; "
            "vals = dict(l.split('=', 1) for l in Path('/etc/surprise-box/env').read_text().splitlines() if '=' in l and not l.startswith('#')); "
            "print(vals.get('BOX_SYNC_TOKEN', '').strip())\"",
        ],
        capture_output=True,
        text=True,
        timeout=20,
        check=True,
    )
    tok = res.stdout.strip()
    if not tok:
        raise RuntimeError("BOX_SYNC_TOKEN is empty")
    return tok


def _kv_str(key: str, val: str) -> dict:
    return {
        "WFItemType": 0,
        "WFKey": {"Value": {"string": key}, "WFSerializationType": "WFTextTokenString"},
        "WFValue": {"Value": {"string": val}, "WFSerializationType": "WFTextTokenString"},
    }


def _kv_input(key: str) -> dict:
    return {
        "WFItemType": 0,
        "WFKey": {"Value": {"string": key}, "WFSerializationType": "WFTextTokenString"},
        "WFValue": {
            "Value": {
                "string": "\ufffc",
                "attachmentsByRange": {
                    "{0, 1}": {"Type": "ExtensionInput"},
                },
            },
            "WFSerializationType": "WFTextTokenString",
        },
    }


def build_plist(endpoint: str, token: str) -> dict:
    dl_uuid = str(uuid.uuid4()).upper()
    val_uuid = str(uuid.uuid4()).upper()
    return {
        "WFWorkflowMinimumClientVersion": 900,
        "WFWorkflowMinimumClientVersionString": "900",
        "WFWorkflowClientVersion": "2605.0.5",
        "WFWorkflowIcon": {
            "WFWorkflowIconStartColor": 4282601983,
            "WFWorkflowIconGlyphNumber": 59771,
        },
        "WFWorkflowImportQuestions": [],
        "WFWorkflowTypes": ["ActionExtension", "NCWidget", "Watch"],
        "WFWorkflowInputContentItemClasses": [
            "WFURLContentItem",
            "WFStringContentItem",
            "WFRichTextContentItem",
        ],
        "WFWorkflowHasShortcutInputVariables": True,
        "WFWorkflowNoInputBehavior": {
            "Name": "WFWorkflowNoInputBehaviorGetClipboard",
            "Parameters": {},
        },
        "WFWorkflowActions": [
            {
                "WFWorkflowActionIdentifier": "is.workflow.actions.downloadurl",
                "WFWorkflowActionParameters": {
                    "UUID": dl_uuid,
                    "WFURL": endpoint,
                    "WFHTTPMethod": "POST",
                    "WFHTTPBodyType": "JSON",
                    "ShowHeaders": True,
                    "WFHTTPHeaders": {
                        "Value": {
                            "WFDictionaryFieldValueItems": [
                                _kv_str("Authorization", f"Bearer {token}"),
                                _kv_str("Content-Type", "application/json"),
                            ]
                        },
                        "WFSerializationType": "WFDictionaryFieldValue",
                    },
                    "WFJSONValues": {
                        "Value": {
                            "WFDictionaryFieldValueItems": [
                                _kv_input("text"),
                                _kv_str("tag", "手机快捷投喂"),
                            ]
                        },
                        "WFSerializationType": "WFDictionaryFieldValue",
                    },
                },
            },
            {
                "WFWorkflowActionIdentifier": "is.workflow.actions.getvalueforkey",
                "WFWorkflowActionParameters": {
                    "UUID": val_uuid,
                    "WFDictionaryKey": "message",
                    "WFInput": {
                        "Value": {
                            "OutputName": "URL 的内容",
                            "OutputUUID": dl_uuid,
                            "Type": "ActionOutput",
                        },
                        "WFSerializationType": "WFTextTokenAttachment",
                    },
                },
            },
            {
                "WFWorkflowActionIdentifier": "is.workflow.actions.notification",
                "WFWorkflowActionParameters": {
                    "WFNotificationActionTitle": "灵感盒",
                    "WFNotificationActionBody": {
                        "Value": {
                            "string": "\ufffc",
                            "attachmentsByRange": {
                                "{0, 1}": {
                                    "OutputName": "词典值",
                                    "OutputUUID": val_uuid,
                                    "Type": "ActionOutput",
                                }
                            },
                        },
                        "WFSerializationType": "WFTextTokenString",
                    },
                    "WFNotificationActionSound": False,
                },
            },
        ],
    }


def main() -> int:
    out_path = Path(sys.argv[1]) if len(sys.argv) > 1 else DEFAULT_OUT
    endpoint = os.environ.get("BOX_SHORTCUT_ENDPOINT", DEFAULT_ENDPOINT).strip() or DEFAULT_ENDPOINT
    token = _fetch_sync_token()
    plist_obj = build_plist(endpoint, token)

    out_path.parent.mkdir(parents=True, exist_ok=True)
    os.chmod(out_path.parent, 0o700)
    with tempfile.TemporaryDirectory() as tmp:
        unsigned = Path(tmp) / "feed-inspiration-box.unsigned.shortcut"
        with unsigned.open("wb") as f:
            plistlib.dump(plist_obj, f, fmt=plistlib.FMT_BINARY)
        subprocess.run(
            ["/usr/bin/shortcuts", "sign", "--mode", "anyone", "--input", str(unsigned), "--output", str(out_path)],
            check=True,
        )
    os.chmod(out_path, 0o600)
    head = out_path.read_bytes()[:4]
    print(f"SIGNED_SHORTCUT_OK path={out_path} bytes={out_path.stat().st_size} magic={head!r}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
