# RF100 Workbench

An independently written temperature monitor and paste-profile reference for the Fortex RF100 reflow oven. The app detects the USB-to-serial adapter, charts and exports readings, and finds manufacturer paste references by part number. Product and manufacturer names identify compatibility and reference sources.

Workbench uses the RF100’s link, temperature, and unlink operations. Use the oven panel or the Fortex application to run a heating cycle.

## Run on Linux

On Debian or Ubuntu, install Python’s Tk and virtual-environment packages. Then run the app from this folder.

```bash
sudo apt install python3-tk python3-venv
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python rf100_app.py
```

Linux typically exposes the Prolific cable as `/dev/ttyUSB0`. If port access fails, check the device’s group with `ls -l /dev/ttyUSB0`. On Debian or Ubuntu it is commonly `dialout`. For a device owned by that group, use `sudo usermod -aG dialout "$USER"` and sign out and back in. [Linux USB serial documentation](https://www.kernel.org/doc/html/v6.6/usb/usb-serial.html)

## Run on Windows

```powershell
py -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe rf100_app.py
```

Workbench preselects a single detected Prolific PL2303GT adapter (`067b:23a3`). Connect the powered oven while idle and close other applications holding the serial port. A successful RF100 reply confirms the link. Use **Demo** to try the interface without hardware.

## Paste profiles

Search the exact part number on the paste label. A unique match loads its reference curve. If an alloy search returns multiple products, select the exact paste. The bundled references link to the manufacturer pages in `paste_profiles.json`. The points approximate the examples where the source publishes a plotted curve.

Paste curves specify conditions at the solder joints. The monitor reads the oven’s sensor. To adapt a paste profile, measure a representative PCB with a thermocouple and compare its peak temperature, time above liquidus, and ramp rates with the paste’s datasheet and the component limits. [Fortex RF100 manual](https://docs.rs-online.com/a377/A700000009046816.pdf#page=9), [Kester reflow guidance](https://www.kester.com/downloads?Command=Core_Download&EntryId=61920#page=3)

## Serial interoperability

Use the RF100 rear DB9 serial port with a USB-to-serial adapter. The observed UART settings are **9600 baud, 8N1**, with hardware and software flow control disabled. [Fortex PC connection instructions](https://docs.rs-online.com/a377/A700000009046816.pdf#page=13)

| Operation | PC to oven | Example oven reply |
| --- | --- | --- |
| Link | `02` | `06` |
| Read temperature | `A1 38 02 23 B2` | `A1 38 02 00 1E 71 B5` for 30 °C |
| Unlink | `03 00 00 C0 81` | `06 42 3F` |

The seven-byte temperature response carries an unsigned 16-bit big-endian value in whole degrees Celsius at byte offsets 3 and 4. Framed messages end with a 16-bit CRC using seed `0xFFFF`, reflected polynomial `0xA001`, final XOR `0`, and high byte first on the wire. The one-byte Link exchange has no CRC.

The command-line tools use the same serial client as the desktop app. The `decode` command reads a device-only USBPcap capture through the optional `tshark` executable.

```text
python rf100.py ports
python rf100.py read --count 3
python rf100.py read --port /dev/ttyUSB0 --count 0 --csv
python rf100.py decode recording.pcapng --temperatures
```

The desktop app and serial link were tested with a real RF100 on Windows. The serial client also passed a pseudo-terminal test on Linux.
