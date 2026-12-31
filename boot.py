import storage
import board
import digitalio
import supervisor

button = digitalio.DigitalInOut(board.GP15)
button.switch_to_input(pull=digitalio.Pull.UP)

if button.value:
    storage.remount("/", readonly=False)
    supervisor.runtime.autoreload = False
    print("boot.py: GP15 HIGH -> Wi-Fi OTA mode (autoreload disabled)")
else:
    print("boot.py: GP15 LOW -> USB drive mode (autoreload enabled)")