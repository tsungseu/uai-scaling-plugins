# @file nav.py
# @brief Map OEM7 navigation records without frame rotation.
# @author Tsung XU
# @date 2026-10-21T15:42:04+08:00
from __future__ import annotations
from decimal import Decimal
import math
import re
import struct
import zlib
from functools import lru_cache
from .common import ReplayError
from pathlib import Path
from .readers import pcap_records, udp_payload


NS = 1_000_000_000


def gps_ns(week, seconds, leap=18):
    return (315964800 + int(week) * 604800 - leap) * NS + int(Decimal(str(seconds)) * NS)


def oem_crc(data):
    return zlib.crc32(data, 0xFFFFFFFF) ^ 0xFFFFFFFF


@lru_cache(maxsize=None)
def enum_values(name):
    text = (Path(__file__).parent.parent / "resources/enums" / (name + ".msg")).read_text()
    return {k: int(v) for k, v in re.findall(r"uint\d+\s+(\w+)=(\d+)", text)}


def enum_value(name, key):
    values = enum_values(name)
    if key not in values:
        raise ReplayError(f"unsupported {name} value: {key}")
    return values[key]


def gcj02(lat, lon):
    # Same formula and bounds as DriverIO ApplyGcj02; input/output are degrees.
    if lon < 72.004 or lon > 137.8347 or lat < 0.8293 or lat > 55.8271:
        return lat, lon
    x, y, pi = lon - 105.0, lat - 35.0, math.pi
    dlat = -100 + 2*x + 3*y + .2*y*y + .1*x*y + .2*math.sqrt(abs(x))
    dlat += (20*math.sin(6*x*pi) + 20*math.sin(2*x*pi))*2/3
    dlat += (20*math.sin(y*pi) + 40*math.sin(y*pi/3))*2/3
    dlat += (160*math.sin(y*pi/12) + 320*math.sin(y*pi/30))*2/3
    dlon = 300 + x + 2*y + .1*x*x + .1*x*y + .1*math.sqrt(abs(x))
    dlon += (20*math.sin(6*x*pi) + 20*math.sin(2*x*pi))*2/3
    dlon += (20*math.sin(x*pi) + 40*math.sin(x*pi/3))*2/3
    dlon += (150*math.sin(x*pi/12) + 300*math.sin(x*pi/30))*2/3
    rad = lat*pi/180
    ee, a = .00669342162296594323, 6378245.0
    magic = 1-ee*math.sin(rad)**2
    return (lat+dlat*180/(a*(1-ee)/(magic*math.sqrt(magic))*pi),
            lon+dlon*180/(a/math.sqrt(magic)*math.cos(rad)*pi))


def _header(name, mid, week, seconds, sequence=0, status=0):
    return {"message_name": name, "message_id": mid, "message_type": 0,
            "sequence_number": int(sequence), "time_status": status,
            "gps_week_number": int(week), "gps_week_milliseconds": int(Decimal(seconds)*1000)}


def ascii_record(record, leap=18):
    body, checksum = record[1:].rsplit(b"*", 1)
    if oem_crc(body) != int(checksum[:8], 16):
        raise ReplayError("NovAtel ASCII CRC mismatch")
    if b";" not in body:
        raise ReplayError("malformed NovAtel ASCII log: missing header delimiter")
    head, fields = body.decode("ascii").split(";", 1)
    h, d = head.split(","), fields.split(",")
    if len(h) < 7:
        raise ReplayError("incomplete NovAtel ASCII header")
    name = h[0]
    stamp = gps_ns(h[5], h[6], leap)
    times = {"UNKNOWN": 20, "APPROXIMATE": 60, "COARSEADJUSTING": 80, "COARSE": 100,
             "COARSESTEERING": 120, "FREEWHEELING": 130, "FINEADJUSTING": 140,
             "FINE": 160, "FINEBACKUPSTEERING": 170, "FINESTEERING": 180, "SATTIME": 200}
    if h[4] not in times:
        raise ReplayError(f"unknown OEM7 time status: {h[4]}")
    if name == "RAWIMUA":
        if len(d) < 2:
            raise ReplayError("incomplete RAWIMUA fields")
        return name, gps_ns(d[0], d[1], leap), None
    if name not in ("BESTGNSSPOSA", "INSPVAXA"):
        return name, stamp, None
    m = {"nov_header": _header(name[:-1], 1429 if name == "BESTGNSSPOSA" else 1465,
                               h[5], h[6], h[2], times[h[4]])}
    pos = {"type": enum_value("NovatelPositionOrVelocityType", d[1])}
    if name == "BESTGNSSPOSA":
        if len(d) < 21 or d[6] != "WGS84":
            raise ReplayError("BESTGNSSPOS requires complete WGS84 fields")
        m.update(sol_status={"status": enum_value("NovatelSolutionStatus", d[0])}, pos_type=pos,
                 lat=float(d[2]), lon=float(d[3]), hgt=float(d[4]), undulation=float(d[5]), datum_id=61,
                 lat_stdev=float(d[7]), lon_stdev=float(d[8]), hgt_stdev=float(d[9]), stn_id=d[10].strip('"'),
                 diff_age=float(d[11]), sol_age=float(d[12]), num_svs=int(d[13]), num_sol_svs=int(d[14]),
                 num_sol_l1_svs=int(d[15]), num_sol_multi_svs=int(d[16]), reserved=int(d[17]),
                 ext_sol_stat={"status": int(d[18],16)}, galileo_beidou_sig_mask=int(d[19],16),
                 gps_glonass_sig_mask=int(d[20],16))
    else:
        if len(d) < 23:
            raise ReplayError("incomplete INSPVAX fields")
        m.update(ins_status={"status": enum_value("NovatelInertialSolutionStatus", d[0])}, pos_type=pos)
        names = ("latitude", "longitude", "height", "undulation", "north_velocity", "east_velocity", "up_velocity",
                 "roll", "pitch", "azimuth", "latitude_stdev", "longitude_stdev", "height_stdev",
                 "north_velocity_stdev", "east_velocity_stdev", "up_velocity_stdev", "roll_stdev", "pitch_stdev", "azimuth_stdev")
        m.update(zip(names, map(float,d[2:21])))
        m.update(ext_sol_status={"status": int(d[21],16)}, time_since_update=int(d[22]))
    return name, stamp, m


def corrimus(record, imu_hz, leap=18):
    lines = record.decode("ascii").strip().splitlines()
    if len(lines) < 2:
        raise ReplayError("invalid abbreviated CORRIMUS")
    h, d = lines[0].split(), lines[1].lstrip("< ").split()
    if len(h) != 3 or len(d) != 9 or int(d[0]) <= 0 or imu_hz <= 0:
        raise ReplayError("invalid abbreviated CORRIMUS")
    count = int(d[0])
    # OEM7 corrected deltas are accumulated over imu_data_count measurements.
    scale = imu_hz / count
    m = {"nov_header": _header("CORRIMUS", 2264, h[1], h[2]), "imu_data_count": count,
         # OEM7 H+52 is float32, while the current MDAS message stores its raw
         # 32-bit word. Preserve those bits (as DriverIO's packed binary reader
         # does), never truncate the ASCII float to an integer.
         "reserved1": struct.unpack("<I", struct.pack("<f",float(d[7])))[0], "reserved2": int(d[8])}
    for name, value in zip(("pitch_rate", "roll_rate", "yaw_rate", "lateral_acc", "longitudinal_acc", "vertical_acc"), d[1:7]):
        m[name] = float(value)*scale
    return gps_ns(h[1], h[2], leap), m


def read_navigation(path, imu_hz=125, leap=18):
    events, raw_times, stats = [], [], {"ascii_crc_checked": 0, "corrimus_without_wire_crc": 0,
                                      "ignored_packets": 0, "imu_measurement_count": 0}
    for offset, capture_ns, frame, _, link in pcap_records(path):
        udp = udp_payload(frame, link)
        if not udp or udp["fragment"]:
            raise ReplayError("RTK input requires complete unfragmented UDP packets")
        payload = udp["payload"]
        if len(payload) != udp["declared_length"]:
            raise ReplayError("truncated RTK UDP payload")
        found = False
        for record in re.findall(br"#(?:RAWIMUA|BESTGNSSPOSA|INSPVAXA),[^#\r\n]*\*[0-9A-Fa-f]{8}", payload):
            found = True
            name, sensor_ns, message = ascii_record(record, leap)
            stats["ascii_crc_checked"] += 1
            if name == "RAWIMUA":
                raw_times.append(sensor_ns)
                continue
            topic = "/sensor/gnss" if name == "BESTGNSSPOSA" else "/sensor/ins"
            typ = "NovatelBestGnssPos" if name == "BESTGNSSPOSA" else "NovatelInspvax"
            events.append((capture_ns, sensor_ns, topic, typ, message, offset))
            converted = dict(message)
            a,b = ("lat","lon") if name == "BESTGNSSPOSA" else ("latitude","longitude")
            converted[a],converted[b] = gcj02(message[a],message[b])
            events.append((capture_ns,sensor_ns,topic+"_gcj02",typ,converted,offset))
        if payload.startswith(b"<CORRIMUS"):
            found = True
            sensor_ns, message = corrimus(payload, imu_hz, leap)
            stats["corrimus_without_wire_crc"] += 1
            stats["imu_measurement_count"] += message["imu_data_count"]
            events.append((capture_ns,sensor_ns,"/sensor/imu","NovatelCorrImu",message,offset))
        if not found:
            if payload.startswith((b"#RAWIMUA",b"#BESTGNSSPOSA",b"#INSPVAXA")):
                raise ReplayError(f"malformed required OEM7 log at PCAP offset {offset}")
            stats["ignored_packets"] += 1
    if not all(any(e[2] == t for e in events) for t in ("/sensor/gnss","/sensor/ins","/sensor/imu")):
        raise ReplayError("required GNSS/INS/CORRIMUS log missing")
    # This fixture-specific rate must agree with original measurement timestamps.
    period = NS / imu_hz
    deltas = [b-a for a,b in zip(raw_times,raw_times[1:])]
    if (not deltas or abs(min(deltas)/period-1) > .005 or
            any(d <= 0 or abs(d/period-round(d/period)) > .005 for d in deltas)):
        raise ReplayError("configured IMU native rate does not match RAWIMUA timestamps")
    stats["imu_measurement_hz"] = imu_hz
    stats["rawimu_rate_validated"] = True
    return sorted(events,key=lambda e:e[0]), stats
