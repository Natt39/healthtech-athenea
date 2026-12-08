# HealthTech by Athenea

Pastillero universal multipatología con ficha crítica de emergencia y botón de pánico (131 + videollamada).
Proyecto Integrado (TIHV43) · Etapa III · Analista Programador · INACAP.

> No diagnostica ni reemplaza la atención médica. En una urgencia con riesgo vital: **llama al 131**.

## Cómo correrlo en tu computador
```bash
cd healthtech-django
python -m venv venv && source venv/bin/activate      # en Windows: venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env        # abre .env y completa DJANGO_SECRET_KEY (instrucción dentro del archivo)
python manage.py migrate
python manage.py test       # deben pasar todas las pruebas
python manage.py createsuperuser
python manage.py runserver  # API en http://127.0.0.1:8000
```
Frontend (otra terminal): `cd healthtech-frontend && python -m http.server 5500` y abre http://127.0.0.1:5500
(agrega `CORS_ALLOWED_ORIGINS=http://127.0.0.1:5500` en tu `.env`).

Para crear un **profesional**: entra a http://127.0.0.1:8000/admin → Perfiles de usuario → cambia el rol a «Profesional de salud».

Lee **CODIGO_GUIA.md** para entender cada archivo.
