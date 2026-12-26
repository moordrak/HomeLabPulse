FROM python:3.13-slim
RUN pip install --no-cache-dir discord.py==2.7.1 && pip install --no-cache-dir --no-deps segno==1.6.6 \
    && useradd --system --no-create-home pulsebot && useradd --system --no-create-home pulseweb
WORKDIR /opt/homelab-pulse
COPY pulse.py novosti.py obavijesti.py zahtjevi.py postavke.py lokalno.py vrijeme.py web.py izvori.json pulse-primijeni docker-pokreni.py ./
COPY web ./web
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 PULSE_PODACI=/data
VOLUME /data
EXPOSE 8080 9102
CMD ["python", "docker-pokreni.py"]
