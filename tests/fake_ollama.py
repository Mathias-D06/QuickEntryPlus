"""A stand-in for `ollama`, used by check_engines.py: no model, no network.
`list` prints a model table; `run <model>` reads the prompt from stdin, logs it (and its
arguments and environment names) to FAKE_OLLAMA_LOG and streams an answer that says whether it
was given an image. FAKE_OLLAMA_MODE "error" fails a run.
"""

import json
import os
import sys

args = sys.argv[1:]
if args[:1] == ["list"]:
    print("NAME          ID            SIZE      MODIFIED")
    print("gemma3:4b     a2af6cc3eb7f  3.3 GB    2 days ago")
    sys.exit(0)
prompt = sys.stdin.read()
with open(os.environ["FAKE_OLLAMA_LOG"], "a", encoding="utf-8") as f:
    f.write(json.dumps({"args": args, "env": sorted(os.environ), "prompt": prompt}) + "\n")
if os.environ.get("FAKE_OLLAMA_MODE") == "error":
    sys.stderr.write("Error: model 'gemma3:4b' not found\n")
    sys.exit(1)
for piece in ("local ", "answer") + ((" with an image",) if "./attachments/" in prompt else ()):
    sys.stdout.write(piece)
    sys.stdout.flush()
