# Oven backends

`oven_backends.py` describes each oven’s serial settings, port detection and session factory. The desktop app works with the session interface while `rf100.py` handles RF100 bytes. The paste catalog and thermal model share no dependency on the USB adapter or oven brand.

A session opens the model-specific link, exposes a temperature reading in degrees Celsius, and closes the link. A backend can provide `open_stop_session` for a dedicated Stop or recovery connection. Implement additional devices against their documented serial interfaces and test on a simulated device before checking real hardware.

## RF100

**Oven reference** shows selected alloy examples and front-panel temperature limits. The manual's alloy table gives oven temperatures for the five stages without dwell times. Its settings section gives READY a 130 °C maximum and HOLD a 230 °C maximum, below some of the alloy examples. COOL ends at its temperature target. [Alloy examples](https://docs.rs-online.com/a377/A700000009046816.pdf#page=16) · [Front-panel settings](https://docs.rs-online.com/a377/A700000009046816.pdf#page=10)

The captured vendor cycle continuously polled temperature and set its heater and fan outputs over serial. `Stop outputs` sends heater 0, fan 0 and run disable and checks their acknowledgements independently. If one command fails, the client still attempts the remaining two. The normal connection and temperature monitor use the observed Link, Read and Unlink messages.

In a supervised bench test, the heater output was zero and the chamber fan kept spinning after disconnecting USB. After reconnecting, a fresh Link timed out. A framed temperature query got a valid reply before a new link, and the chamber fan stopped after the oven acknowledged explicit zero outputs and run disable. This establishes that the PC session and a commanded fan state persisted through the interruption on this unit. The heater’s behavior on link loss remains unverified.

To recover after reconnecting, click **Stop outputs** or run `python rf100.py stop`. The client checks for a responding RF100 session before opening a fresh link. A validated Stop sent over serial requires a working connection. Use the oven controls or power switch if the oven needs to stop while USB is unavailable.
