# ReflowDeck

ReflowDeck is a Linux-first desktop workbench for reflow ovens, starting with the Fortex RF100. It detects the USB-to-serial adapter, charts and exports readings, finds paste profiles by exact part number, and estimates joint temperatures from the oven trace. Product and manufacturer names identify compatibility and reference sources.

The RF100 backend supports monitoring and **Stop outputs**. Use the oven panel or the Fortex application to run a heating cycle. [RF100 control status and backend design](docs/oven-backends.md)

Open **Oven reference** for example stage temperatures by alloy and the RF100 front-panel limits. Use the paste library for a time-temperature curve for your exact product. [Fortex RF100 manual, page 16](https://docs.rs-online.com/a377/A700000009046816.pdf#page=16)

## Prebuilt downloads

Download the archive for your platform and extract the complete `ReflowDeck` folder. Python and the paste catalog are included. [GitHub Releases](https://github.com/LordOfTheToroids/reflowdeck/releases)

- **Windows x64.** Open `ReflowDeck.exe` in the extracted folder.
- **Ubuntu x86-64.** Open a terminal in the extracted folder and run `./ReflowDeck`. Ubuntu 22.04 and 24.04 are the release build and compatibility targets. Run it from a desktop session.

Use **Demo** to check the desktop and charts before connecting the oven. Regular pushes produce testable archives in GitHub Actions. A version tag produces a prerelease with both platforms and a `SHA256SUMS` file. [Build runs](https://github.com/LordOfTheToroids/reflowdeck/actions)

## Run from source on Linux

On Debian or Ubuntu, install Python’s Tk and virtual-environment packages. Then run the app from this folder.

```bash
sudo apt install python3-tk python3-venv
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python reflowdeck.py
```

Linux typically exposes the Prolific cable as `/dev/ttyUSB0`. If port access fails, check the device’s group with `ls -l /dev/ttyUSB0`. On Debian or Ubuntu it is commonly `dialout`. For a device owned by that group, use `sudo usermod -aG dialout "$USER"` and sign out and back in. [Linux USB serial documentation](https://www.kernel.org/doc/html/v6.6/usb/usb-serial.html)

## Run from source on Windows

```powershell
py -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe reflowdeck.py
```

ReflowDeck preselects a single detected Prolific PL2303 adapter with USB ID `067b:23a3`. Connect the powered oven while idle and close other applications holding the serial port. A successful RF100 reply confirms the link. Use **Demo** to try the interface without hardware.

## Paste profiles

Search the exact part number on the paste label. A unique match loads its reference curve. If an alloy search returns multiple products, select the exact paste. The bundled references link to the manufacturer pages in `paste_profiles.json`. The points approximate the examples where the source publishes a plotted curve.

The catalog includes Chip Quik **SMD291AX50T3**, **SMD291SNL50T3**, and **TS391SNL10**, plus reference entries for other SAC305, leaded, and low-temperature products. The summary identifies curves that ReflowDeck constructed from a published process window.

Use **Import CSV** to add curves to your local library. A two-column export asks for the manufacturer and part number. A catalog CSV with those columns imports several products together. Imports persist between launches and are labelled in search results. The shared catalog uses JSON. [CSV and JSON formats](CONTRIBUTING.md)

## Estimate joint temperatures

Enable **Joint estimate** on a live or recorded oven trace. A first-order thermal model assumes a single lag in seconds between the oven sensor and a representative joint. The amber line shows the resulting estimate. **Start °C** is optional and otherwise uses the first oven reading. The 20 s default is illustrative. Adjust it to see sensitivity, or fit it to a measured board trace. Selecting a paste with a reflow threshold adds estimated seconds above that threshold. [Heat-transfer model](https://bpb-us-e1.wpmucdn.com/sites.mit.edu/dist/6/1810/files/2024/04/AHTTv600.pdf#page=211)

**Preview lag** treats the manufacturer curve as a hypothetical oven trace and computes a joint estimate before a run. Paste datasheet curves describe board temperatures. Attachment, copper and airflow change how individual joints respond, so verify your production profile with one or more board thermocouples. [Thermocouple placement for reflow profiling](https://kicthermal.com/article-paper/reflow-profiling-for-next-generation-solder-alloys-2/)

## Serial interoperability

Use the RF100 rear DB9 serial port with a USB-to-serial adapter. The observed UART settings are **9600 baud, 8N1**, with hardware and software flow control disabled. [Fortex PC connection instructions](https://docs.rs-online.com/a377/A700000009046816.pdf#page=13)

| Operation | PC to oven | Example oven reply |
| --- | --- | --- |
| Link | `02` | `06` |
| Read temperature | `A1 38 02 23 B2` | `A1 38 02 00 1E 71 B5` for 30 °C |
| Stop outputs | `A0 34 01 00 7A 62`, `A0 35 01 00 BA 33`, `A0 36 01 00 BA C3` | `A0 34 01 E2 A6`, `A0 35 01 72 A7`, `A0 36 01 82 A7` |
| Unlink | `03 00 00 C0 81` | `06 42 3F` |

The seven-byte temperature response carries an unsigned 16-bit big-endian value in whole degrees Celsius at byte offsets 3 and 4. Framed messages end with a 16-bit CRC using seed `0xFFFF`, reflected polynomial `0xA001`, final XOR `0`, and high byte first on the wire. The one-byte Link exchange has no CRC.

The command-line tools use the same serial client as the desktop app. The `decode` command reads a device-only USBPcap capture through the optional `tshark` executable.

```text
python rf100.py ports
python rf100.py read --count 3
python rf100.py read --port /dev/ttyUSB0 --count 0 --csv
python rf100.py decode recording.pcapng --temperatures
```

The desktop app and serial link were tested with a real RF100 on Windows. On Ubuntu, the desktop smoke test used a simulated oven and the serial client passed a separate pseudo-terminal test.

## Related projects

- BMecke’s `reflow-oven-gui` has autodetection, profiles and a simulator. Its documented supported controller is the Beta Layout Reflow Kit V3 PRO. [Source](https://github.com/BMecke/reflow-oven-gui)
- T-962 ReflowOS is alternative firmware for the T-962 with a serial API and profile import/export. [Source](https://github.com/Lexithean/T-962_ReflowOS)
- picoReflow is a Raspberry Pi-based controller for ovens with direct access to their sensors and outputs. [Source](https://github.com/apollo-ng/picoReflow)

## License and sources

The original ReflowDeck software and documentation use MIT. Manufacturer names and referenced data sheet material carry the applicable rights of their owners. Prebuilt archives include notices for the bundled runtime components. [MIT license](LICENSE) · [Paste catalog sources](DATA-NOTICE.md)
