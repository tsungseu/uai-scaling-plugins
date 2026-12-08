# @file lidar.py
# @brief Decode EM4 packets for offline visualization.
# @author Tsung XU
# @date 2026-10-21T15:42:04+08:00
from collections import Counter
import hashlib
import struct
import numpy as np
from .readers import pcap_records, udp_payload
from .common import ReplayError


def packets(path):
    for _, ns, data, _, link in pcap_records(path):
        u = udp_payload(data, link)
        if u and not u['fragment']:
            b = u['payload']
            if len(b) != u['declared_length']:
                raise ReplayError('truncated lidar datagram')
            yield ns, u['dest_port'], b


def calibration(path):
    return calibration_packets(packets(path))


def calibration_packets(records):
    """Accept packet iterators too, including independently recorded scan payloads."""
    values, times = [], []
    for ns, port, b in records:
        if b[:4] == b'\xa5\xff\x00\xae':
            if len(b) != 1162 or b[67:70] != bytes([4,20,26]):
                raise ReplayError('unsupported DIFOP2 geometry')
            values.append(b[67:1146]); times.append(ns)
    if not values or len(set(values)) != 1:
        raise ReplayError('missing/changing DIFOP2 calibration; no approximate fallback')
    b=values[0]
    yaw=np.frombuffer(b[3:29],dtype='>i2').astype(float)*.01
    # The v1.1 table says 26 bytes for 26 VCSEL yaw values. Its signedness/
    # packing is underspecified. All bytes in this clip are zero: unambiguous.
    if np.any(yaw):
        raise ReplayError('nonzero VCSEL yaw requires clarified vendor packing')
    return {'pitch':np.frombuffer(b[29:1069],dtype='>i2').astype(float)*.01,
            'surface':np.frombuffer(b[1069:1077],dtype='>i2').astype(float)*.01,
            'roll':struct.unpack('>h',b[1077:1079])[0]*.01,
            'sha256':hashlib.sha256(b).hexdigest(), 'difop_count':len(values),
            'first_calibration_ns':min(times),'last_calibration_ns':max(times)}


def decode_frame(payloads, cal):
    if len(payloads)!=2400: raise ReplayError('incomplete EM4 frame')
    b=np.frombuffer(b''.join(payloads),dtype=np.uint8).reshape(2400,1084)
    counts=b[:,4].astype(np.uint16)*256+b[:,5]
    columns=b[:,22].astype(np.uint16)*256+b[:,23]
    if not np.array_equal(counts,np.arange(1,2401)) or not np.array_equal(columns,np.arange(2400)//2):
        raise ReplayError('EM4 packet/column gaps, duplicates or ordering mismatch')
    if not (np.all(b[:,8]==4) and np.all(b[:,26]==1) and np.all(b[:,30]==0x70)):
        raise ReplayError('only strongest-return uncompressed EM4 admitted')
    surface=b[:,27].astype(int)-1
    if np.any((surface<0)|(surface>3)): raise ReplayError('invalid surface')
    yaw=(b[:,24].astype(np.uint16)*256+b[:,25]).view(np.int16).astype(float)*.01
    # Two consecutive packets per column, each with 260 sequential channels.
    # This row-order inference is reported explicitly; no nominal FOV substitute.
    rows=np.arange(260)[None,:]+(np.arange(2400)%2)[:,None]*260
    pitch=np.deg2rad(cal['pitch'][rows]+cal['surface'][surface,None])
    pixels=b[:,32:1072].reshape(2400,260,4)
    radius=(pixels[:,:,0].astype(np.uint16)*256+pixels[:,:,1])*.005
    y=np.deg2rad(yaw)[:,None]
    x=radius*np.cos(pitch)*np.cos(y)
    yy=radius*np.cos(pitch)*np.sin(y)
    z=radius*np.sin(pitch)
    roll=np.deg2rad(cal['roll']); yy,z=yy*np.cos(roll)-z*np.sin(roll),yy*np.sin(roll)+z*np.cos(roll)
    # Keep ALL nonzero returns, including unknown point_attribute values.
    # Quality filtering would require protocol/firmware version reconciliation.
    valid=radius>0
    points=np.empty((int(valid.sum()),6),dtype='<f4')
    for i,a in enumerate((x,yy,z,pixels[:,:,2],pixels[:,:,3],np.broadcast_to(rows,radius.shape))):points[:,i]=a[valid]
    attrs=Counter(dict(zip(*np.unique(pixels[:,:,3],return_counts=True))))
    return points, {str(int(k)):int(v) for k,v in attrs.items()},int((~valid).sum())
