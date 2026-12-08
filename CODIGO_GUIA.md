# Guía del código — HealthTech by Athenea

## Cómo viaja un dato (ejemplo: botón de pánico)
`index.html` (botón) → `app.js` (función del botón de pánico) → `POST /api/v1/panico/` →
`api/urls.py` (ruta) → `api/views.py` (PanicoViewSet.create) → `api/panico.py` (activar_panico) →
`api/models.py` (EventoPanico) → PostgreSQL.

## Backend (`healthtech-django/`)
| Archivo | Para qué sirve | Lo que hay que saber |
|---|---|---|
| `api/models.py` | Las tablas | Patologia, Medicamento, RegistroToma, FichaCritica, EventoPanico, AuditoriaAcceso. Aquí están los **índices** y la restricción «un solo pánico abierto por usuario». |
| `api/serializers.py` | Validan y limpian lo que llega | `limpiar_texto` rechaza `<` y `>` (anti XSS); `validar_dosis` acepta 1, 1/2, 1+1/4. |
| `api/views.py` | La lógica de cada endpoint | `MisRecursosMixin` = «cada paciente ve solo lo suyo». `PanicoViewSet` = reglas del paciente y del profesional. |
| `api/panico.py` | Foto fija de la medicación, sala de videollamada, auditoría | Se separó para poder probarlo solo. |
| `api/permissions.py` | Roles | paciente, médico (profesional) y administrador. |
| `api/exceptions.py` | Errores en JSON uniforme | `ConflictoToma` = HTTP 409 (doble confirmación). |
| `api/tests.py` | 66 pruebas automáticas | Corren con `python manage.py test`. Son tu evidencia para la rúbrica. |
| `core/settings.py` | Configuración | Lee secretos desde variables de entorno (`.env`). |

## Frontend (`healthtech-frontend/`)
- `index.html`: las 5 vistas (acceso, pastillero, tratamientos y ficha, pánico, profesional).
- `style.css`: paleta Athenea (turquesa + ciruela solo para emergencia), letra de 18 px, botones de 48 px.
- `app.js`: 7 secciones numeradas. Empieza leyendo la sección 1 (sesión con JWT) y la 6 (pánico).
- `config.js`: la URL de la API.

## Reglas de seguridad que verás en el código (para la defensa)
1. Lo ajeno responde **404**, no 403 (no revela que existe).
2. El profesional **solo** ve datos con un incidente abierto y cada consulta queda en `AuditoriaAcceso`.
3. La auditoría es de solo inserción (el modelo impide editar o borrar).
4. La sala de videollamada usa un nombre aleatorio sin datos personales.
5. Doble confirmación de toma → 409. Doble pulsación del pánico → un solo incidente.

## Preguntas típicas de defensa
- *¿Por qué el profesional no ve todos los pacientes?* Mínimo privilegio: solo ve lo necesario y mientras hay una emergencia.
- *¿Qué pasa si falla la videollamada?* El 131 y la ficha siguen visibles (el botón de llamar no depende de internet de datos).
- *¿Qué no hace la app?* No diagnostica, no indica dosis y no reemplaza la urgencia.
