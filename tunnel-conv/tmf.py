"""터널 단면 측량 파일(.tmf, 머리 'T_V1.x') 읽기 — 측점 한 곳의 단면 측정점들

구조(5_330.tmf로 확인, 리틀엔디언 double):
  0x00 'T_V1.4'  0x14 기계점 X(북) · 0x1c Y(동) · 0x24 H  · 0x34 스테이션(m — 원래 프로그램의 '스테이션 6.600'과 같은 값, km 아님)
  0xdc 중심선 X(북) · 0xe4 Y(동) · 0x10c 계획고 EL · 0x12c 점 수(int32) · 0x130 스테이션(m, 0x34와 같음)
  0x140부터 점마다 0xc0바이트: 경사거리 · 수평각(북 기준 시계, 도) · 연직각(천정 기준, 도) · Y(동) · X(북) · Z ·
    0x48 축방향 어긋남(스테이션차) · 0x58 계획고 · 0x70 설계 구간 번호(int32: 1 왼벽 · 2 왼아치 · 3 오른아치 · 4 오른벽) · 0x78 설계 둘레 거리 · 0x80 설계 가로 · 0x88 설계 높이 ·
    0x90 여굴량(측정 − 설계, + = 바깥) · 0x98 측정 좌우거리 · 0xa0 측정 높이차 (좌우 − = 왼쪽, 높이 = 계획고 기준)
    지반고(원래 프로그램 표) = 계획고 + 높이차 = 측정점 Z
  검산: 기계점 + 경사거리·각도로 계산한 좌표 = 파일 좌표(mm), 측정 높이 − 설계 높이 = 차이
"""
import math
import struct

REC, START = 0xC0, 0x140


def read_tmf(data):
    if not data.startswith(b'T_V'):
        raise ValueError("터널측량 파일(TMF) 머리('T_V')가 아닙니다.")
    if len(data) < START + 0xB0:
        raise ValueError('측정점이 없는 파일입니다.')
    d = lambda o: struct.unpack_from('<d', data, o)[0]
    q = lambda o: struct.unpack_from('<q', data, o)[0]
    hdr = dict(ver=data[:8].split(b'\0')[0].decode('ascii', 'replace'),
               inst=dict(N=d(0x14), E=d(0x1C), H=d(0x24)), sta=d(0x34),
               cl=dict(N=d(0xDC), E=d(0xE4), EL=d(0x10C)))
    i32 = lambda o: struct.unpack_from('<i', data, o)[0]
    cnt = i32(0x12C) if len(data) >= 0x130 else 0
    pts = []
    b = START
    while b + 0xB0 <= len(data) and (cnt <= 0 or len(pts) < cnt):
        f = [d(b + 8 * j) for j in range(22)]
        seg = i32(b + 0x70)
        if not all(math.isfinite(x) for x in f[:6]) or not (0 < f[0] < 1000):
            break
        pts.append(dict(g=0, seg=seg, sd=f[0], hz=f[1], v=f[2], E=f[3], N=f[4], Z=f[5], along=f[9], refEL=f[11],
                        s=f[15], dx=f[16], dy=f[17], dev=f[18], mx=f[19], my=f[20]))
        b += REC
    if not pts:
        raise ValueError('측정점을 읽지 못했습니다.')
    # 측선 나누기: 오른벽(4)까지 간 뒤 왼쪽(1·2)부터 다시 시작하면 다음 측선(한 파일에 단면을 두 번 훑은 경우, 5_330).
    # 3점 안 되는 조각은 앞 측선에 붙임 — 6_600(2,1,1,3,4)·7_800(3,2,1,4,4,4)처럼 순서만 섞인 것은 한 측선
    cuts, seen4 = [0], False
    for k, p in enumerate(pts):
        if k and seen4 and p['seg'] <= 2 and p['seg'] < pts[k - 1]['seg']:
            cuts.append(k); seen4 = False
        seen4 = seen4 or p['seg'] >= 4
    cuts = [c for i, c in enumerate(cuts) if i == 0 or (len(pts) - c >= 3 and c - cuts[i - 1] >= 3)]
    for i, c in enumerate(cuts):
        for p in pts[c:]: p['g'] = i
    # 검산: 기계점에서 계산한 좌표와 파일 좌표 차이(최대, m)
    err = 0.0 if any(hdr['inst'].values()) else None   # 기계점이 0이면(19.8.TMF) 검산 못 함
    for p in (pts if err is not None else []):
        hd = p['sd'] * math.sin(math.radians(p['v']))
        n = hdr['inst']['N'] + hd * math.cos(math.radians(p['hz']))
        e = hdr['inst']['E'] + hd * math.sin(math.radians(p['hz']))
        z = hdr['inst']['H'] + p['sd'] * math.cos(math.radians(p['v']))
        err = max(err, abs(n - p['N']), abs(e - p['E']), abs(z - p['Z']))
    hdr['chk'] = round(err, 4) if err is not None else None
    hdr['n'] = len(pts)
    hdr['groups'] = len(cuts)
    devs = [p['dev'] for p in pts]
    hdr['devMin'], hdr['devMax'], hdr['devAvg'] = min(devs), max(devs), sum(devs) / len(devs)
    return dict(hdr=hdr, pts=pts)


if __name__ == '__main__':
    import json, sys
    print(json.dumps(read_tmf(open(sys.argv[1], 'rb').read()), ensure_ascii=False)[:600])
