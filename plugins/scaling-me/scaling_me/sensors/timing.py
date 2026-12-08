# @file timing.py
# @brief Bind point timestamps and deskew lidar scans.
# @author Tsung XU
# @date 2026-10-23T20:39:53+08:00
import hashlib
import numpy as np
from .common import ReplayError
from .lidar import packets, decode_frame


NS = 1_000_000_000


def device_ns(b):
    if len(b) != 1084 or b[:4] != b'\x55\xaa\x5a\xa5':
        raise ReplayError('invalid native EM4 MSOP')
    if (b[8], b[9], b[20], b[21], b[26], b[30]) != (4, 3, 1, 10, 1, 0x70):
        raise ReplayError('unsupported EM4 acquisition mode')
    us = int.from_bytes(b[16:20], 'big')
    if us >= 1_000_000: raise ReplayError('invalid device microseconds')
    # 28..29 are RESERVED. Never use them for intra-packet time.
    return int.from_bytes(b[10:16], 'big')*NS + us*1000


def raw_scans(pcap):
    buf, arrival, stamps = [], [], []
    previous, old_mid, scan = None, None, 0
    for received, _, b in packets(pcap):
        if b[:4] != b'\x55\xaa\x5a\xa5': continue
        t = device_ns(b); seq = int.from_bytes(b[4:6], 'big')
        if seq != len(buf)+1 or int.from_bytes(b[22:24], 'big') != (seq-1)//2:
            raise ReplayError('MSOP sequence/column gap, duplicate or partial scan')
        if previous is not None and t < previous: raise ReplayError('nonmonotonic device time')
        previous = t; buf.append(b); arrival.append(received); stamps.append(t)
        if len(buf) == 2400:
            mid = (stamps[0]+stamps[-1])//2
            if old_mid is not None and mid <= old_mid: raise ReplayError('nonmonotonic scan midpoint')
            yield scan, buf, np.array(stamps, dtype=np.int64), np.array(arrival, dtype=np.int64), mid
            scan += 1; old_mid = mid; buf, arrival, stamps = [], [], []
    if buf: raise ReplayError('incomplete final MSOP scan')


def point_binding(payloads, stamps, midpoint):
    """One row-major mask, constructed BEFORE filtering, for all per-point data."""
    b = np.frombuffer(b''.join(payloads), dtype=np.uint8).reshape(2400, 1084)
    samples = b[:, 32:1072].reshape(2400, 260, 4)
    mask = (samples[:, :, 0] != 0) | (samples[:, :, 1] != 0)
    ids = np.flatnonzero(mask.ravel()).astype('<u4')
    times = stamps[ids//260]
    offsets = times - int(midpoint)
    if len(offsets) and (offsets.min() < -(2**31) or offsets.max() >= 2**31):
        raise ReplayError('signed point offset exceeds INT32')
    offsets = offsets.astype('<i4')
    return ids, times, offsets, {
        'point_id_sha256': hashlib.sha256(ids.tobytes()).hexdigest(),
        'mask_sha256': hashlib.sha256(mask.tobytes()).hexdigest(),
        'time_offset_sha256': hashlib.sha256(offsets.tobytes()).hexdigest(),
        'msop_sha256': hashlib.sha256(b.tobytes()).hexdigest()}


def decoded_scans(pcap, cal):
    for scan, payloads, stamps, arrival, mid in raw_scans(pcap):
        ids, times, offsets, audit = point_binding(payloads, stamps, mid)
        points, attributes, zeros = decode_frame(payloads, cal)
        if len(points) != len(ids): raise ReplayError('point/time/mask length disagreement')
        yield {'scan_id': scan, 'midpoint_ns': mid, 'points': points, 'point_ids': ids,
               'point_times': times, 'offsets': offsets, 'audit': audit,
               'zero_range': zeros, 'attributes': attributes,
               'first_ns': int(stamps[0]), 'last_ns': int(stamps[-1])}


def nearest(stamps, target, threshold=8_000_000):
    a = np.asarray(stamps, dtype=np.int64)
    if not len(a) or np.any(np.diff(a) <= 0): raise ReplayError('camera times must strictly increase')
    i = int(np.searchsorted(a, target))
    candidates = [j for j in (i-1, i) if 0 <= j < len(a)]
    best = min(candidates, key=lambda j: (abs(int(a[j])-target), int(a[j])))
    if abs(int(a[best])-target) > threshold: raise ReplayError('camera/lidar pairing exceeds 8 ms')
    return best


def quat_from_matrix(r):
    # Symmetric Davenport matrix, stable at 180 degrees. eigh returns xyzw.
    xx, xy, xz = r[0]; yx, yy, yz = r[1]; zx, zy, zz = r[2]
    k = np.array([[xx-yy-zz, xy+yx, xz+zx, zy-yz],
                  [xy+yx, yy-xx-zz, yz+zy, xz-zx],
                  [xz+zx, yz+zy, zz-xx-yy, yx-xy],
                  [zy-yz, xz-zx, yx-xy, xx+yy+zz]])/3
    _, vectors = np.linalg.eigh(k); q = vectors[:, -1][[3, 0, 1, 2]]
    return q if q[0] >= 0 else -q


def quat_matrices(q):
    w, x, y, z = q.T
    return np.stack([1-2*(y*y+z*z), 2*(x*y-z*w), 2*(x*z+y*w),
                     2*(x*y+z*w), 1-2*(x*x+z*z), 2*(y*z-x*w),
                     2*(x*z-y*w), 2*(y*z+x*w), 1-2*(x*x+y*y)], axis=1).reshape(-1, 3, 3)


def enu_basis(lat, lon):
    s, c, sl, cl = np.sin(lat), np.cos(lat), np.sin(lon), np.cos(lon)
    return np.array([[-sl, cl, 0], [-s*cl, -s*sl, c], [c*cl, c*sl, s]])


def ecef(lat, lon, h):
    a, e2 = 6378137.0, 6.6943799901413165e-3
    n = a/np.sqrt(1-e2*np.sin(lat)**2)
    return np.array([(n+h)*np.cos(lat)*np.cos(lon), (n+h)*np.cos(lat)*np.sin(lon),
                     (n*(1-e2)+h)*np.sin(lat)])


class Poses:
    def __init__(self, stamps, translations, quaternions, valid=None):
        self.ts = np.array(stamps, dtype=np.int64)
        self.t = np.array(translations, dtype=np.float64)
        self.q = np.array(quaternions, dtype=np.float64)
        if len(self.ts) < 2 or np.any(np.diff(self.ts) <= 0): raise ReplayError('invalid INS time sequence')
        if self.t.shape != (len(self.ts), 3) or self.q.shape != (len(self.ts), 4): raise ReplayError('pose array shape')
        finite = np.isfinite(self.t).all(axis=1) & np.isfinite(self.q).all(axis=1)
        norm = np.linalg.norm(self.q, axis=1); finite &= norm > 0
        self.valid = finite if valid is None else finite & np.asarray(valid, dtype=bool)
        self.q[self.valid] /= norm[self.valid, None]
        self.q[~self.valid] = [1, 0, 0, 0]; self.t[~self.valid] = 0

    @classmethod
    def from_ins(cls, rows, t_v_i):
        flags = [r['valid_state'] and all(np.isfinite(r[k]) for k in
                 ('latitude', 'longitude', 'height', 'undulation', 'roll', 'pitch', 'azimuth')) and
                 -90 <= r['latitude'] <= 90 and -180 <= r['longitude'] <= 180 for r in rows]
        if not any(flags): raise ReplayError('no valid INS origin')
        first = rows[flags.index(True)]
        lat0, lon0 = np.deg2rad([first['latitude'], first['longitude']])
        origin = ecef(lat0, lon0, first['height']+first['undulation']); a0 = enu_basis(lat0, lon0)
        ned_enu = np.array([[0., 1, 0], [1, 0, 0], [0, 0, -1]])
        rfu_frd = ned_enu.copy(); translations, qs = [], []
        for row, valid in zip(rows, flags):
            if not valid:
                translations.append(np.zeros(3)); qs.append([1, 0, 0, 0]); continue
            lat, lon = np.deg2rad([row['latitude'], row['longitude']])
            roll, pitch, yaw = np.deg2rad([row['roll'], row['pitch'], row['azimuth']])
            cr, sr, cp, sp, cy, sy = np.cos(roll), np.sin(roll), np.cos(pitch), np.sin(pitch), np.cos(yaw), np.sin(yaw)
            rx = np.array([[1., 0, 0], [0, cr, -sr], [0, sr, cr]])
            ry = np.array([[cp, 0, sp], [0, 1, 0], [-sp, 0, cp]])
            rz = np.array([[cy, -sy, 0], [sy, cy, 0], [0, 0, 1.]])
            r_w_i = a0 @ enu_basis(lat, lon).T @ ned_enu @ rz @ ry @ rx @ rfu_frd
            r_w_v = r_w_i @ t_v_i[:3, :3].T
            p_w_i = a0 @ (ecef(lat, lon, row['height']+row['undulation']) - origin)
            translations.append(p_w_i - r_w_v @ t_v_i[:3, 3]); qs.append(quat_from_matrix(r_w_v))
        return cls([r['timestamp_ns'] for r in rows], translations, qs, flags)

    def query(self, times):
        times = np.asarray(times, dtype=np.int64).reshape(-1)
        pos = np.searchsorted(self.ts, times, side='left')
        right = np.clip(pos, 0, len(self.ts)-1)
        exact = self.ts[right] == times
        left = np.where(exact, right, np.maximum(0, right-1))
        gap = self.ts[right]-self.ts[left]
        valid = ((times >= self.ts[0]) & (times <= self.ts[-1]) & self.valid[left] & self.valid[right] &
                 (exact | ((gap > 0) & (gap <= 30_000_000))))
        alpha = np.divide(times-self.ts[left], gap, out=np.zeros(len(times)), where=gap > 0)[:, None]
        qa, qb = self.q[left], self.q[right].copy(); dot = np.sum(qa*qb, axis=1)
        qb[dot < 0] *= -1; dot = np.clip(np.abs(dot), 0, 1)
        q = (1-alpha)*qa + alpha*qb
        curved = dot < .9995
        theta = np.arccos(dot[curved])[:, None]; a = alpha[curved]
        q[curved] = (np.sin((1-a)*theta)*qa[curved]+np.sin(a*theta)*qb[curved])/np.sin(theta)
        q /= np.linalg.norm(q, axis=1)[:, None]
        return quat_matrices(q), (1-alpha)*self.t[left]+alpha*self.t[right], valid


def to_world(points, point_times, poses, t_v_l):
    unique, inv = np.unique(point_times, return_inverse=True)
    rs, ts, valid = poses.query(unique)
    out = np.empty((len(points), 3), dtype=np.float64)
    covered = valid[inv]
    for i in range(0, len(points), 65536):
        sl = slice(i, i+65536); j = inv[sl]
        v = np.asarray(points[sl, :3], dtype=np.float64) @ t_v_l[:3, :3].T + t_v_l[:3, 3]
        out[sl] = np.einsum('nij,nj->ni', rs[j], v) + ts[j]
    out[~covered] = np.nan
    return out, covered
