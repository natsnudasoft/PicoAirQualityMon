import os
import sys
import json
import time
import shutil
import hashlib
import http.client
import py_compile
import subprocess
import unittest
import urllib.request
import urllib.error

SETTINGS_FILE = "settings.toml"
REQUIREMENTS_FILE = "requirements.txt"
STATE_FILE = ".deploy_state.json"
VENDOR_LIB_DIR = "vendor_lib"
LOCAL_LIB_DIR = "lib"

FILES_TO_SYNC = [
    "code.py",
    "air_quality_api.py",
    "air_quality_eeprom_logger.py",
]
FOLDERS_TO_SYNC = [
    "static",
    "fonts",
]

def load_settings():
    if not os.path.exists(SETTINGS_FILE):
        print(f"Error: {SETTINGS_FILE} not found.")
        sys.exit(1)
    try:
        import tomllib
        with open(SETTINGS_FILE, "rb") as f:
            data = tomllib.load(f)
    except ImportError:
        data = {}
        with open(SETTINGS_FILE, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if line and not line.startswith("#") and "=" in line:
                    k, v = [part.strip() for part in line.split("=", 1)]
                    data[k] = v.strip('"').strip("'")

    token = data.get("API_UPDATE_PASSWORD")
    pico_ip = data.get("PICO_IP")
    cp_version = data.get("CIRCUITPYTHON_VERSION", "11.0.1")

    if not token:
        print(f"Error: API_UPDATE_PASSWORD missing in {SETTINGS_FILE}")
        sys.exit(1)
    if not pico_ip:
        print(f"Error: PICO_IP missing in {SETTINGS_FILE}")
        sys.exit(1)

    return pico_ip, token, cp_version

def run_tests():
    if not os.path.isdir("tests"):
        print("1. No 'tests' directory found, skipping unit tests.")
        return True
    print("1. Running local unit tests...")
    loader = unittest.TestLoader()
    suite = loader.discover("tests")
    total = suite.countTestCases()
    if total == 0:
        print("   -> No unit tests found in 'tests/', skipping.")
        return True
    print(f"   -> Discovered {total} unit test(s):")
    runner = unittest.TextTestRunner(verbosity=2)
    result = runner.run(suite)
    if result.wasSuccessful():
        print(f"   -> All {total} unit test(s) passed.")
        return True
    failed = len(result.failures) + len(result.errors)
    print(f"   -> {failed} of {total} unit test(s) failed.")
    return False

def get_file_hash(filepath):
    with open(filepath, "rb") as f:
        return hashlib.sha256(f.read()).hexdigest()

def get_dir_hash(directory):
    if not os.path.isdir(directory):
        return None
    hasher = hashlib.sha256()
    for root, dirs, files in os.walk(directory):
        dirs[:] = sorted(d for d in dirs if d != "__pycache__" and not d.endswith(".dist-info"))
        for file in sorted(files):
            if file.endswith(".pyc"):
                continue
            full_path = os.path.join(root, file)
            rel_path = os.path.relpath(full_path, directory).replace("\\", "/")
            hasher.update(rel_path.encode("utf-8"))
            hasher.update(get_file_hash(full_path).encode("utf-8"))
    return hasher.hexdigest()

def build_local_lib(last_state, cp_version, force=False):
    reqs_exist = os.path.exists(REQUIREMENTS_FILE)
    vendor_exists = os.path.isdir(VENDOR_LIB_DIR)

    if not reqs_exist and not vendor_exists:
        print("\n3. No requirements.txt or vendor_lib found, skipping local ./lib build.")
        return False

    current_req_hash = get_file_hash(REQUIREMENTS_FILE) if reqs_exist else None
    current_vendor_hash = get_dir_hash(VENDOR_LIB_DIR) if vendor_exists else None

    lib_missing = not os.path.isdir(LOCAL_LIB_DIR)
    version_changed = last_state.get("CIRCUITPYTHON_VERSION") != cp_version
    reqs_changed = reqs_exist and (force or lib_missing or version_changed or last_state.get(REQUIREMENTS_FILE) != current_req_hash)
    vendor_changed = vendor_exists and (force or lib_missing or last_state.get(VENDOR_LIB_DIR) != current_vendor_hash)

    if not reqs_changed and not vendor_changed:
        print("\n3. Local ./lib folder is already up to date.")
        return False

    print(f"\n3. Building local ./lib folder (CircuitPython {cp_version})...")
    os.makedirs(LOCAL_LIB_DIR, exist_ok=True)

    if reqs_changed:
        try:
            import circup.commands
        except ImportError:
            print("\nError: 'circup' is not installed in this Python environment.")
            print(f"Install it by running: \"{sys.executable}\" -m pip install circup")
            sys.exit(1)

        temp_boot_out = "boot_out.txt"
        try:
            with open(temp_boot_out, "w", encoding="utf-8") as f:
                f.write(f"Adafruit CircuitPython {cp_version} on 2026-01-01; Generic Board with generic\n")

            subprocess.run([
                sys.executable, "-c",
                "from circup.commands import main; main()",
                "--path", ".",
                "install", "-r", REQUIREMENTS_FILE
            ], check=True)
        finally:
            if os.path.exists(temp_boot_out):
                os.remove(temp_boot_out)

        last_state[REQUIREMENTS_FILE] = current_req_hash
        last_state["CIRCUITPYTHON_VERSION"] = cp_version

    if vendor_changed:
        copied_items = set()
        for root, dirs, files in os.walk(VENDOR_LIB_DIR):
            dirs[:] = [d for d in dirs if d != "__pycache__" and not d.endswith(".dist-info")]
            for file in files:
                if file.endswith(".pyc"):
                    continue
                src_file = os.path.join(root, file)
                rel_path = os.path.relpath(src_file, VENDOR_LIB_DIR)
                dst_file = os.path.join(LOCAL_LIB_DIR, rel_path)
                os.makedirs(os.path.dirname(dst_file), exist_ok=True)
                shutil.copy2(src_file, dst_file)
                copied_items.add(rel_path.split(os.sep)[0])

        for item in sorted(copied_items):
            print(f"   -> Copied vendor library: {item}")
        last_state[VENDOR_LIB_DIR] = current_vendor_hash

    print("   -> Local ./lib folder updated (copy ./lib to CIRCUITPY/lib via USB if needed).")
    return True

def gather_files():
    targets = [f for f in FILES_TO_SYNC if os.path.exists(f)]
    for folder in FOLDERS_TO_SYNC:
        if os.path.isdir(folder):
            for root, _, files in os.walk(folder):
                for file in files:
                    targets.append(os.path.join(root, file).replace("\\", "/"))
    return targets

def check_device_writable(pico_ip):
    url = f"http://{pico_ip}/api/v1/system/status"
    try:
        with urllib.request.urlopen(url, timeout=5) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            if not data.get("ota_writable", False):
                print("\nNotice: Pico filesystem is read-only to Wi-Fi (SPDT switch is in USB mode).")
                print("Falling back to local lib-only mode (flip switch & power-cycle for Wi-Fi OTA).")
                return False
            return True
    except Exception as e:
        print(f"\nNotice: Could not reach Pico at {pico_ip} ({e}).")
        print("Falling back to local lib-only mode.")
        return False

def wait_for_write_complete(pico_ip, timeout=15):
    deadline = time.time() + timeout
    while time.time() < deadline:
        conn = http.client.HTTPConnection(pico_ip, 80, timeout=5)
        try:
            conn.request("GET", "/api/v1/system/update_status", headers={"Connection": "close"})
            resp = conn.getresponse()
            data = json.loads(resp.read().decode("utf-8"))
            if data.get("last_write_error"):
                raise RuntimeError(f"Pico flash write error: {data['last_write_error']}")
            if data.get("pending_writes", 0) == 0:
                return
        except (TimeoutError, OSError, http.client.HTTPException):
            pass
        finally:
            conn.close()
        time.sleep(0.25)
    raise TimeoutError(f"Timed out waiting for Pico to finish writing to flash at {pico_ip}")

def upload_file(pico_ip, local_path, remote_path, token, retries=3):
    with open(local_path, "rb") as f:
        data = f.read()

    headers = {
        "X-Update-Token": token,
        "X-Filename": remote_path,
        "Content-Type": "application/octet-stream",
        "Connection": "close",
    }

    last_status = 200
    for attempt in range(1, retries + 1):
        conn = http.client.HTTPConnection(pico_ip, 80, timeout=15)
        try:
            conn.request("POST", "/api/v1/system/update", body=data, headers=headers)
            resp = conn.getresponse()
            resp.read()
            last_status = resp.status
            if last_status >= 400:
                raise RuntimeError(f"HTTP {last_status} uploading {remote_path}")
            break
        except http.client.RemoteDisconnected:
            time.sleep(2)
            last_status = 200
            break
        except (TimeoutError, OSError, http.client.HTTPException) as e:
            if attempt == retries:
                raise
            print(f"    -> Hiccup ({e}), retrying ({attempt}/{retries})...")
            time.sleep(1.0)
        finally:
            conn.close()

    wait_for_write_complete(pico_ip)
    return last_status

def reboot_pico(pico_ip, token):
    conn = http.client.HTTPConnection(pico_ip, 80, timeout=5)
    try:
        conn.request("POST", "/api/v1/system/reboot", body=b"", headers={"X-Update-Token": token, "Connection": "close"})
        conn.getresponse().read()
    except Exception:
        pass
    finally:
        conn.close()

def main():
    force = "--force" in sys.argv
    lib_only = "--lib-only" in sys.argv
    pico_ip, token, cp_version = load_settings()

    if not run_tests():
        print("\nAborting deploy: Unit tests failed!")
        sys.exit(1)

    targets = gather_files()
    print("\n2. Checking Python syntax...")
    for filepath in targets:
        if filepath.endswith(".py"):
            py_compile.compile(filepath, doraise=True)

    last_state = {}
    if not force and os.path.exists(STATE_FILE):
        with open(STATE_FILE, "r", encoding="utf-8") as f:
            last_state = json.load(f)

    build_local_lib(last_state, cp_version, force=force)

    if lib_only:
        with open(STATE_FILE, "w", encoding="utf-8") as f:
            json.dump(last_state, f, indent=2)
        print("\nCompleted in --lib-only mode.")
        return

    print(f"\n4. Checking Pico filesystem mode at {pico_ip}...")
    if not check_device_writable(pico_ip):
        with open(STATE_FILE, "w", encoding="utf-8") as f:
            json.dump(last_state, f, indent=2)
        print("Local state saved. Copy ./lib and project files via USB if setting up a new device.")
        return

    print("\n5. Uploading modified project files...")
    uploaded_count = 0
    for filepath in targets:
        current_hash = get_file_hash(filepath)
        if not force and last_state.get(filepath) == current_hash:
            continue

        print(f"  Uploading {filepath}...")
        status = upload_file(pico_ip, filepath, filepath, token)
        print(f"    -> Done (HTTP {status})")
        last_state[filepath] = current_hash
        uploaded_count += 1

    with open(STATE_FILE, "w", encoding="utf-8") as f:
        json.dump(last_state, f, indent=2)

    if uploaded_count == 0:
        print("\nEverything is already up to date on the Pico.")
    else:
        print(f"\nUploaded {uploaded_count} file(s). Triggering reboot...")
        reboot_pico(pico_ip, token)
        print("Done!")

if __name__ == "__main__":
    main()