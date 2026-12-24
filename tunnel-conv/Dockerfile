# 터널관리 도면 서비스: DWG → DXF 변환(LibreDWG 0.15) + 선형·데이터 추출(ezdxf)
FROM debian:trixie-slim AS ldwg
RUN apt-get update && apt-get install -y --no-install-recommends build-essential curl ca-certificates xz-utils python3 pkg-config && rm -rf /var/lib/apt/lists/*
WORKDIR /src
RUN curl -sfL https://github.com/LibreDWG/libredwg/releases/download/0.15/libredwg-0.15.tar.xz | tar xJ
WORKDIR /src/libredwg-0.15
RUN ./configure --disable-bindings --disable-docs --prefix=/opt/ldwg > /tmp/conf.log 2>&1 || (tail -30 /tmp/conf.log; exit 1)
RUN make -j8 > /tmp/make.log 2>&1 || (grep -m20 -i error /tmp/make.log; tail -20 /tmp/make.log; exit 1)
RUN make install > /dev/null

FROM python:3.13-slim-trixie
LABEL org.opencontainers.image.title="exec — 터널관리 도면 서비스" org.opencontainers.image.authors="박순환"
COPY --from=ldwg /opt/ldwg /opt/ldwg
ENV PATH=/opt/ldwg/bin:$PATH LD_LIBRARY_PATH=/opt/ldwg/lib PYTHONUNBUFFERED=1 TZ=Asia/Seoul DATA_DIR=/data
RUN pip install --no-cache-dir ezdxf==1.4.5 shapely==2.2.0 openpyxl==3.1.5 xlrd==2.0.2 pdfplumber==0.11.11 olefile==0.47 defusedxml==0.7.1 && useradd -u 1000 -m app && mkdir /data && chown app /data
WORKDIR /app
COPY extract.py docs.py tmf.py tpf.py server.py ./
USER app
EXPOSE 8790
HEALTHCHECK --interval=30s --timeout=5s CMD python -c "import urllib.request;urllib.request.urlopen('http://127.0.0.1:8790/healthz')" || exit 1
CMD ["python", "server.py"]
