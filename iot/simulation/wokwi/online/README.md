# Bins on the Wokwi website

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
