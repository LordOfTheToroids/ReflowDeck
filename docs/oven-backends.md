# Oven backends

`oven_backends.py` describes each oven’s serial settings, port detection and session factory. The desktop app works with the session interface while `rf100.py` handles RF100 bytes. The paste catalog and thermal model share no dependency on the USB adapter or oven brand.

A session opens the model-specific link, exposes a temperature reading in degrees Celsius, and closes the link. A backend can declare `can_stop_outputs` when it provides a verified Stop operation. Implement additional devices against their documented serial interfaces and test on a simulated device before checking real hardware.

## RF100

The captured vendor cycle continuously polled temperature and set its heater and fan outputs over serial. `Stop outputs` sends heater 0, fan 0 and run disable and checks their acknowledgements independently. If one command fails, the client still attempts the remaining two. The normal connection and temperature monitor use the observed Link, Read and Unlink messages.

The next bench check is to characterize what the RF100 does when it loses the host while remote run mode is active. Start with heater output held at zero, use the fan as the observable output, and check whether the fan and remote mode release after the USB lead is disconnected. Record the observed timeout and verify the front-panel stop. An active heating backend also needs verification of its abort and loss-of-link behavior under a supervised test before enabling routine operation.
