FROM python:3.12-slim-bookworm

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PORT=8080

WORKDIR /app

# Minimal runtime shared libraries required by OpenSeesPy and IfcOpenShell
RUN apt-get update && apt-get install -y --no-install-recommends \
    libgomp1 \
    libgfortran5 \
    libopenblas0 \
    liblapack3 \
    libelf1 \
    libtcl8.6 \
    libtk8.6 \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Build-time physics & OpenBIM verification
RUN python -c "import openseespy.opensees as ops; import ifcopenshell; import ezdxf; print('Docker physics check OK')"

COPY . .

EXPOSE 8080

# Single worker keeps in-memory RunStore and local SQLite state consistent per Cloud Run instance
CMD ["sh", "-c", "uvicorn app:app --host 0.0.0.0 --port ${PORT:-8080} --workers 1"]
