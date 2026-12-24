# Predictive Pathway Roof
An IoT project that serves as a automated roof not just upon detecting water droplets on the rain sensor but also predicts rain by predicting rain precipitation using its own prediction model. This project supports SDG 11 by making the city pathways much safer and resilient.
![Model](images/iot_model.jpg)

At USM, a lot of walkways between buildings are open or only partly covered and the recently rain in Penang often comes suddenly. A normal automatic roof with a rain sensor only reacts after the rain has already started, so people walking through still get wet in the first few seconds. So instead of only reacting to the sensor, this system also runs its own rain prediction model trained on five years of local weather data, and it uses both sensor and prediction model to decide when to close and reopen the walkway roof as the model predicts whether will it rain in the next 2 hours and gets ready early.

![Architecture](images/System_Architecture.png)
