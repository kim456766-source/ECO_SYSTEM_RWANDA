#!/usr/bin/env python
"""Make paste-ready kits for the Wokwi WEBSITE (wokwi.com) from the per-bin projects in bins/.

Each kit online/<BIN>/ has only 3 files: sketch.ino (config.h and secrets.h built in, so one
file to paste), diagram.json and libraries.txt. wokwi.com compiles the code itself: no
arduino-cli, no build step.

    python build_online_kits.py            # all bins
"""
import re
import shutil
from pathlib import Path

HERE = Path(__file__).resolve().parent
SRC = HERE / "bins"
OUT = HERE / "online"

SECRETS_BLOCK = re.compile(r'#if __has_include\("secrets\.h"\)\s*\n#include "secrets\.h"\s*\n#else\s*\n#include "secrets\.example\.h"\s*\n#warning[^\n]*\n#endif\s*\n')


def body(path):
    text = path.read_text(encoding="utf-8").replace("\r\n", "\n")
    return "\n".join(line for line in text.split("\n") if line.strip() != "#pragma once").strip() + "\n"


def make_kit(project):
    sketch = (project / "sketch.ino").read_text(encoding="utf-8").replace("\r\n", "\n")
    config = "// ---------------- bin settings (was config.h) ----------------\n" + body(project / "config.h")
    secrets = "// ---------------- Wi-Fi + MQTT broker (was secrets.h) ----------------\n" + body(project / "secrets.h")
    assert sketch.count('#include "config.h"') == 1 and SECRETS_BLOCK.search(sketch), project.name
    sketch = sketch.replace('#include "config.h"\n', config, 1)
    sketch = SECRETS_BLOCK.sub(lambda _m: secrets, sketch, count=1)
    kit = OUT / project.name
    kit.mkdir(parents=True, exist_ok=True)
    (kit / "sketch.ino").write_text(sketch, encoding="utf-8")
    shutil.copyfile(project / "diagram.json", kit / "diagram.json")
    shutil.copyfile(project / "libraries.txt", kit / "libraries.txt")


def main():
    projects = sorted(p for p in SRC.iterdir() if p.is_dir() and (p / "sketch.ino").exists())
    for p in projects:
        make_kit(p)
    (OUT / "README.md").write_text("""# Bins on the Wokwi website

For one bin (example BIN-000001):

1. Open https://wokwi.com/projects/new/esp32 (signed in, so you can save it).
2. sketch.ino tab: select all and paste online/BIN-000001_.../sketch.ino
3. diagram.json tab: select all and paste online/BIN-000001_.../diagram.json
4. Library Manager (or the tab menu > New file > libraries.txt): paste libraries.txt
   (MQTT, ArduinoJson, DHT sensor library, Adafruit Unified Sensor)
5. Save, name it "ECOSMART BIN-000001", then press the green Play button.

The board sends to broker.hivemq.com on topic ecosmart/zones/<ZONE>/bins/<BIN>/telemetry;
run_mqtt_listener picks it up and the dashboard follows. Regenerate after changing a bin:
python build_online_kits.py
""", encoding="utf-8")
    print(f"{len(projects)} kits in {OUT}")


if __name__ == "__main__":
    main()
