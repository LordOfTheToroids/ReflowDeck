# ReflowDeck quickstart

Extract the full archive and keep the `ReflowDeck` folder together. Both packages contain Python, Tcl/Tk, pySerial and the paste catalog.

## Linux

On Ubuntu Desktop 22.04 or newer, open `ReflowDeck` in the extracted folder or run `./ReflowDeck` from a terminal in that folder. A lean Ubuntu installation needs a graphical session and the X11 libraries used by Tk. Install `libtk8.6` if they are missing.

## Windows

Open `ReflowDeck.exe` in the extracted folder. Install the Microsoft Visual C++ x64 Redistributable if Windows reports a missing runtime DLL. The preview executable is unsigned. [Microsoft runtime download](https://aka.ms/vc14/vc_redist.x64.exe)

Open **Demo** to try charts and paste search on either platform. For a real RF100, connect its USB-to-serial adapter while the oven is idle and close other applications using the port. See `README.md` for serial permissions and `docs/oven-backends.md` for the RF100 control behavior.
