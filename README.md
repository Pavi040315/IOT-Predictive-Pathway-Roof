# Predictive Pathway Roof
An IoT project that serves as a automated roof not just upon detecting water droplets on the rain sensor but also predicts rain by predicting rain precipitation using its own prediction model. This project supports SDG 11 by making the city pathways much safer and resilient. It uses a rain sensor and servo motor on an ESP32 NodeMCU-32s together with a rain prediction model (Random Forest algorithm) I trained myself where both connected through MQTT to a Google Cloud VM.

## Cardboard Model of the Walkway
![Model](images/iot_model.jpg)

At USM, a lot of walkways between buildings are open or only partly covered and the recently rain in Penang often comes suddenly. A normal automatic roof with a rain sensor only reacts after the rain has already started, so people walking through still get wet in the first few seconds. So instead of only reacting to the sensor, this system also runs its own rain prediction model trained on five years of local weather data, and it uses both sensor and prediction model to decide when to close and reopen the walkway roof as the model predicts whether will it rain in the next 2 hours and gets ready early.

## How it Works
![Architecture](images/System_Architecture.png)
1. The rain sensor send signal to ESP32 whether it is wet or dry.
2. The ESP32 sends the signal to cloud every 2s over MQTT protocol.
3. On the Google cloud VM, the decision engine receives and processes the sensor data and asks the predictive model whether will it rain in next 2 hours.
4. Based on both sensor data and cloud engine decision, the MQTT protocol command will be sent back whether to keep the roof open, close or prepare to close the roof.
5. The servo motor connected to the roof moves and respective LED light lights up upon receiving the data from ESP32.
6. Every reading, prediction and decision is saved in MongoDB and the dashboard shows the data in live.
If the ESP32 loses the cloud for more than 10 seconds and the sensor is wet, it closes the roof on its own, so the walkway is still protected when the network is down.

## Hardware 
| Component | Usage | ESP32 pin |
| --- | --- | --- |
| NodeMCU-32S (ESP32) | Main controller, Wi-Fi + MQTT | - |
| FC-37 rain plate + LM393 module | Detects water (digital output, LOW = wet) | GPIO 23 |
| SG90 servo | Opens and closes the roof flap | GPIO 17 |
| Green LED | Indicate roof opening | GPIO 25 |
| Yellow LED | Indicate rain predicted in 2hrs (warning signal) | GPIO 26 |
| Red LED | Indicate roof closed | GPIO 27 |
| Breadboard, jumper wires, 220 Ω resistors | Wiring | - |

## Software 
i. On the ESP32
- Arduino IDE with the ESP32 board package
- Libraries: PubSubClient (MQTT) and ESP32Servo

ii. On the cloud (Google Cloud Compute Engine)
- VM: e2-medium, Ubuntu 22.04, zone asia-southeast1-b
- Mosquitto (MQTT broker)
- MongoDB (database)
- Python in a virtual environment, packages in requirements.txt (mainly paho-mqtt, pymongo, streamlit, pandas, scikit-learn, joblib, requests)

iii. Data
- Open-Meteo: historical hourly weather for training and live hourly weather for predictions

## Files in this Repository
| File | Purpose | 
| --- | --- |
| firmware/cpc357_project.ino |  ESP32 code |
| train_model.py | downloads weather history and trains the model |
| rain_features.py | builds the model inputs and runs predict_now() |
| rain_model.joblib | the trained model (so you don't have to retrain) |
| model_report.md | training results |
| decision_engine.py | the rules + MQTT, runs 24/7 on the VM |
| dashboard.py | Streamlit dashboard |
| deploy/ | systemd service files |
| images/ | diagrams, charts and photos |
| requirements.txt |  Python packages |

## Project Setup
1. Create Virtual Machine
- Created VM (e2-medium, Ubuntu 22.04) in Google Cloud
- Add a firewall rule that allows TCP 1883 for MQTT message protocol and TCP 8501 for dashboard.

2. Install Mosquitto
- sudo apt install -y mosquitto mosquitto-clients
- Create /etc/mosquitto/conf.d/roof.conf with:
    - listener 1883 0.0.0.0
    - allow_anonymous true

3. Install MongoDB
- sudo apt-get install gnupg curl
- Add the official MongoDB public GPG key for package verification: curl -fsSL https://pgp.mongodb.com/server-9.asc | \ sudo gpg -o /usr/share/keyrings/mongodb-server-9.gpg \ --dearmor
- Add MongoDB repository for Ubuntu 24.04:  echo "deb [ arch=amd64,arm64 signed-by=/usr/share/keyrings/mongodb-server-9.gpg ]
https://repo.mongodb.org/apt/ubuntu resolute/mongodb-org/9.0 multiverse" | sudo tee
/etc/apt/sources.list.d/mongodb-org-9.0.list
- then install MongoDB and Pymongo:
  - sudo apt-get update
  - sudo apt-get install -y mongodb-org
  - sudo apt install -y python3-pymongo
- Configure the system service management to start the DB:
  - sudo systemctl daemon-reload
  - sudo systemctl enable mongod
  - sudo systemctl start mongod

4. Get the code and Python packages
- git clone https://github.com/Pavi040315/IOT-Predictive-Pathway-Roof.git ~/roof
- cd ~/roof
- python3 -m venv venv
- source venv/bin/activate
- pip install -r requirements.txt

5. Train the model
- This step is optional because rain_model.joblib is already included
- python train_model.py
- This downloads 2021–2025 weather data from Open-Meteo's Historical Weather API (https://archive-api.open-meteo.com/v1/archive) and train a new model along with model_report as markdown file.

6. Run the engine and dashboard as services
- Run them as services so that they can keep run after I close SSH, they restart by themselves if they crash and start automatically when the VM reboots.
- sudo cp deploy/*.service /etc/systemd/system/
- sudo systemctl daemon-reload
- sudo systemctl enable --now roof-engine roof-dashboard
- systemctl status roof-engine roof-dashboard
- journalctl -u roof-engine -f

7. Flash the ESP32
- Install the ESP32 board package and the PubSubClient and ESP32Servo libraries in Arduino IDE.
- Open the firmware file cpc357_project.ino.
- Change YOUR_WIFI_NAME, YOUR_WIFI_PASSWORD and the MQTT host (your VM's IP).
- Upload, then open the Serial Monitor at 115200 baud. You should see it connect to Wi-Fi and MQTT.

8. Open the dashboard
- htto://<your-VM-IP>:8501

## Problems I faced throughout the Project
- eduroam doesn't work with the ESP32 (it needs a username/password login), so I used a hotspot.
- Servo motor was not working properly as intended due to issue with motor itself, so i changed new motor. Initially I thought the MQTTX protocol couldn't properly communicate as the cloud is sending data every 2s.
- The roof reopened right after I sent CLOSE command using MQTTX manually. In order to manually control the motor, need to set manual command to roof/override MQTT topic first in MQTTX application. Then, change to roof/cmd topic and can send OPEN/PREPARE/CLOSE commands. Later, should change back to auto command in roof/override MQTT topic to ensure the IoT runs as intended.

## MQTT Topics
|Topic |	From → To |	Message|
| --- | --- | --- |
|roof/telemetry	| ESP32 → engine |	JSON every 2 s, example: {"rain":0,"roof":"OPEN","prepare":0,"mode":"cloud","rssi":-27,"uptime":319}|
|roof/status |	ESP32 → engine |	online, or offline (sent by the broker as a Last Will if the ESP32 drops)|
|roof/cmd |	engine → ESP32	| OPEN, CLOSE, PREPARE |
|roof/mode |	user → engine |	demo or real (waiting time changes for each mode) example: in demo mode is 10s whereas in real mode is 15min|
|roof/override |	user → engine |	auto, rain, clear or manual |
|roof/engine	| engine → anyone |	current engine state (retained) |

## How the roof decides
### Situation
|Situation |	What happens |
| --- | --- | 
|Wet and rain predicted	| Close straight away |
|Wet, but no rain predicted	| Wait a few seconds to make sure it's real rain, not a splash, then close. If it dries first, ignore it |
|Dry, rain predicted, roof open |	Yellow LED warning (PREPARE) |
|Rain no longer predicted	| Clear the warning |
|Closed, dry and no rain predicted |	Reopen after a short hold |
|Closed and dry for a long time, even if rain is still predicted	| Reopen anyway (max wait), so the walkway is never closed for nothing |

### Timers
|	|Confirm wet |	Hold before reopening |	Max wait |	New prediction|
| --- | --- | --- | --- | --- |
|Real mode	| 15s	| 5min	| 15min	| every 10min|
|Demo mode |	5s |	10s |	15s |	every 60s|

The weather inputs only change once an hour, so predicting more often than that wouldn't help.

## The rain prediction model
- Question it answers: will there be at least 0.5 mm of rain in the next 2 hours at USM?
- Data used to train the model: hourly weather for USM (lat 5.3567, lon 100.3018) from 2021 to 2025.
- Inputs features (20): temperature, humidity, dew point spread, pressure and how it changed in the last 1–3 h, cloud cover, wind, time of day, month, and recent rain.
- Split: trained on 2021–2023, tuned on 2024 and tested on 2025 data.
- Model used: random forest, rain alert threshold 35% (chosen to catch around 80% of rainy hours).

Results on 2025:
|Metric	| Value|
| --- | --- |
|ROC-AUC |	0.839|
|Recall |	0.772|
|Precision	| 0.456|

### How well the model predicts rain (tested on 2025 data)
![ROC and precision-recall curves for the rain model on 2025 test data](images/model_curves.png)
*Left: ROC curve, the random forest scores AUC 0.84 (0.5 = random guess).
Right: precision–recall curve. At my 35% threshold it catches about 77% of rainy hours and about half of its warnings are real rain.*

### Which feature the model looks at most
![Feature importance of the rain model](images/model_features.png)
*Recent rain (rain_now, rain_3h) matters most, followed by humidity and pressure changes.*


Honest limitation: the model is strongest when rain is already around, since recent rain is its most important input. For rain starting from completely dry conditions it catches about 46% of cases. That's why the rain sensor is still used: the prediction helps the roof get ready early and the sensor makes sure it closes when rain actually arrives.

The dashboard also shows Open-Meteo's own forecast next to my model, for comparison only. The decisions use my model.

## Running the demo
Waiting for real rain isn't practical on camera, so:
1. Change to the roof/mode MQTT topic and set demo command so the timers are in seconds not in minutes.
2. Use roof/override topic to set the forecast:
- clear: act like no rain is predicted
- rain: act like rain is predicted
- auto: use the real model again
- manual: pause the engine so roof/cmd topic can be used manually by sending OPEN/PREPARE/CLOSE commands
3. Use a few drops of water on the sensor plate to simulate the "rain".

## Limitations and future work
- The MQTT broker has no password right now. Next step: username/password and TLS.
- More sensors (humidity, wind, light) on the microcontroller itself could improve the rain prediction.
- Retrain the model regularly with newer weather data.













