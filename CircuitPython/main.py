import time
import board
import adafruit_dht
import adafruit_bh1750
import adafruit_bmp280
import adafruit_ds3231
import os
import analogio
import alarm
import supervisor
import microcontroller

# If True, stays awake, keeps USB active, logs every TEST_INTERVAL_SEC
# If False, uses DEEP SLEEP and dynamic DHT polling
TEST_MODE = False  

# Test Mode Settings
TEST_INTERVAL_SEC = 3

# Production Mode Settings (Deep Sleep)
WAKEUP_INTERVAL_MIN = 2.5  # Wakes up exactly at xx:00:00, xx:02:30, xx:05:00...
RETRY_INTERVAL_SEC = 3     # Pause between failed DHT attempts
MAX_RETRIES = 80           # Max attempts before giving up (80 * 3s = ~4 mins)
CSV_FILE_PATH = "/sd/sensor_data.csv"

print("Booting... 5 seconds to press CTRL+C before sensor init...")
time.sleep(5) 

# Sensor & Hardware Setup
dht_device = adafruit_dht.DHT22(board.D13)
i2c = board.I2C()

# RTC (DS3231 / HW-084)
try:
    ds3231 = adafruit_ds3231.DS3231(i2c)
    print("DS3231 RTC initialized.")
except Exception as e:
    print(f"RTC Error: {e}")
    ds3231 = None

# Battery
vbat_voltage = analogio.AnalogIn(board.A3)

bh1750 = None
try:
    bh1750 = adafruit_bh1750.BH1750(i2c)
    print("BH1750 initialized.")
except Exception as e:
    print(f"BH1750 Error: {e}")

bmp280 = None
try:
    bmp280 = adafruit_bmp280.Adafruit_BMP280_I2C(i2c, address=0x76)
    bmp280.sea_level_pressure = 1013.25
    print("BMP280 initialized.")
except Exception as e:
    print(f"BMP280 Error: {e}")

def get_current_timestamp():
    """Reads the time from the external DS3231 RTC"""
    if ds3231 is not None:
        t = ds3231.datetime
    else:
        t = time.localtime() 
    return f"{t.tm_mday:02d}.{t.tm_mon:02d}.{t.tm_year} {t.tm_hour:02d}:{t.tm_min:02d}:{t.tm_sec:02d}"

def get_battery_voltage():
    """Calculates the true battery voltage in Volts"""
    return (vbat_voltage.value * 3.3) / 65535 * 2

def readDhtSensor():
    try:
        t = dht_device.temperature
        h = dht_device.humidity
        if t is not None and h is not None:
            return t, h
        return None
    except RuntimeError:
        return None
    except Exception as err:
        dht_device.exit()
        raise err

def get_sensor_csv_line():
    """Reads sensors, returns formatted CSV string AND a boolean if DHT was successful."""
    timestamp = get_current_timestamp()

    dht_t, dht_h = "", ""
    bmp_t, bmp_p, bmp_a = "", "", ""
    lux_val = ""

    bat_v = get_battery_voltage()
    bat_str = f"{bat_v:.2f}V"

    # DHT Logic
    dht_data = readDhtSensor()
    has_dht = False
    dht_str = "DHT22: N/A"
    
    if dht_data is not None:
        has_dht = True
        dht_t, dht_h = f"{dht_data[0]:.1f}", f"{dht_data[1]:.1f}"
        dht_str = f"DHT-Temp: {dht_t}°C, Hum: {dht_h}%"

    lux_str = "Light: N/A"
    if bh1750 is not None:
        try:
            lux_val = f"{bh1750.lux:.1f}"
            lux_str = f"Light: {lux_val} Lux"
        except Exception:
            pass

    bmp_str = "BMP280: N/A"
    if bmp280 is not None:
        try:
            bmp_t = f"{bmp280.temperature:.1f}"
            bmp_p = f"{bmp280.pressure:.1f}"
            bmp_a = f"{bmp280.altitude:.1f}"
            bmp_str = f"BMP-Temp: {bmp_t}°C, Press: {bmp_p} hPa, Alt: {bmp_a}m"
        except Exception:
            pass

    print(f"[{timestamp}] -> Bat: {bat_str} | {dht_str} | {bmp_str} | {lux_str}")
    csv_line = f"{timestamp},{dht_t},{dht_h},{bmp_t},{bmp_p},{bmp_a},{lux_val},{bat_v:.2f}\n"
    
    return csv_line, has_dht

if TEST_MODE:
    print("\n========================================")
    print("TEST MODE ENABLED")
    print("========================================\n")
    
    while True:
        csv_line, _ = get_sensor_csv_line()
        
        # Immediate save for test mode
        if "sd" in os.listdir("/"):
            if "sensor_data.csv" not in os.listdir("/sd"):
                with open(CSV_FILE_PATH, "w") as file:
                    file.write("Timestamp,DHT_Temp_C,DHT_Humidity,BMP_Temp_C,BMP_Pressure_hPa,BMP_Altitude_m,Light_Lux,Battery_V\n")
            with open(CSV_FILE_PATH, "a") as file:
                file.write(csv_line)
                
        time.sleep(TEST_INTERVAL_SEC)

else:
    
    burst_cache = []
    dht_success = False
    attempts = 0
    
    # Take measurements until DHT works or we hit the timeout limit
    while not dht_success and attempts < MAX_RETRIES:
        csv_line, has_dht = get_sensor_csv_line()
        burst_cache.append(csv_line)
        attempts += 1
        
        if has_dht:
            dht_success = True
            print(f"[ INFO ] DHT successful after {attempts} attempt(s)!")
        else:
            if attempts < MAX_RETRIES:
                time.sleep(RETRY_INTERVAL_SEC)
                
    if not dht_success:
        print("[ WARN ] DHT failed completely. Giving up for this cycle.")
            
    # Save directly to SD
    try:
        if "sd" in os.listdir("/"):
            if "sensor_data.csv" not in os.listdir("/sd"):
                with open(CSV_FILE_PATH, "w") as file:
                    file.write("Timestamp,DHT_Temp_C,DHT_Humidity,BMP_Temp_C,BMP_Pressure_hPa,BMP_Altitude_m,Light_Lux,Battery_V\n")
            
            with open(CSV_FILE_PATH, "a") as file:
                for line in burst_cache:
                    file.write(line)
            print(f"[{get_current_timestamp()}] -> Saved {attempts} records to SD!")
        else:
            print(f"[{get_current_timestamp()}] -> No SD card. Data for this burst is skipped.")
    except Exception as e:
        print(f"[{get_current_timestamp()}] -> SD Error: {e}")

    # Calculate exact sleep time to the next interval mark using RTC time
    current_time = ds3231.datetime if ds3231 is not None else time.localtime()
    current_minute = current_time.tm_min
    current_second = current_time.tm_sec
    
    seconds_past_hour = (current_minute * 60) + current_second
    interval_seconds = int(WAKEUP_INTERVAL_MIN * 60)
    
    seconds_to_sleep = interval_seconds - (seconds_past_hour % interval_seconds)
    
    if seconds_to_sleep < 5:
        seconds_to_sleep += interval_seconds

    print(f"\n[ Zzz ] Going to Deep Sleep for {seconds_to_sleep} seconds...")
    
    # Enter Deep Sleep OR stay awake for USB Data Transfer
    if supervisor.runtime.usb_connected:
        print("\n[ INFO ] USB connection detected! Deep Sleep blocked.")
        print("[ INFO ] Drive remains active for file transfer. Safe to copy data!")
        
        while supervisor.runtime.usb_connected:
            time.sleep(2)
            
        print("\n[ INFO ] USB disconnected. Resetting for clean Deep Sleep cycle...")
        time.sleep(1)
        microcontroller.reset()
        
    else:
        # True Deep Sleep for solar/battery operation
        time_alarm = alarm.time.TimeAlarm(monotonic_time=time.monotonic() + seconds_to_sleep)
        alarm.exit_and_deep_sleep_until_alarms(time_alarm)