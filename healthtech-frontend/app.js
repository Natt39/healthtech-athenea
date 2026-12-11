/* =====================================================================
   HealthTech by Athenea — lógica del frontend (JavaScript puro)
   Orden del archivo:
     1. Utilidades y sesión (JWT)      4. Pastillero diario y alertas
     2. Cambio de vista                5. Tratamientos y ficha crítica
     3. Acceso (login / registro)      6. Botón de pánico (paciente)
                                       7. Panel del profesional (solo lectura)
   API_BASE_URL viene de config.js.
   ===================================================================== */

// ------------------------------------------------------------------ 1. Utilidades y sesión
const $ = id => document.getElementById(id);
const API = `${String(API_BASE_URL).trim().replace(/\/+$/, '')}/api/v1`;
const DIAS = ['domingo', 'lunes', 'martes', 'miercoles', 'jueves', 'viernes', 'sabado']; // getDay() empieza en domingo

let token = localStorage.getItem('ath_token');
let refreshToken = localStorage.getItem('ath_refresh');
let rol = localStorage.getItem('ath_rol');
let medicamentos = [];          // lista que se muestra en el pastillero
let incidenteAbierto = null;    // incidente de pánico del paciente (si hay)
let temporizador = null;        // revisa la hora de las tomas

/** Escapa texto antes de ponerlo en innerHTML (evita XSS: OWASP A03). */
function seguro(valor) {
  return String(valor ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#039;' }[c]));
}

/** La API responde {ok, status, data}. Esta función devuelve solo "data" (o un error legible). */
async function leerJSON(res) {
  const texto = await res.text();
  if (!texto) return {};
  try {
    const cuerpo = JSON.parse(texto);
    if (cuerpo.ok === false) return { error: cuerpo.error?.message || 'Error en la solicitud.', detalles: cuerpo.error?.details };
    return cuerpo.ok === true ? cuerpo.data : cuerpo;
  } catch { return { error: `Respuesta inesperada del servidor (HTTP ${res.status}).` }; }
}

function textoError(datos, porDefecto) {
  const partes = [];
  const recorrer = (v, campo = '') => {
    if (typeof v === 'string') partes.push(campo ? `${campo}: ${v}` : v);
    else if (Array.isArray(v)) v.forEach(x => recorrer(x, campo));
    else if (v && typeof v === 'object') Object.entries(v).forEach(([k, x]) => recorrer(x, k));
  };
  recorrer(datos?.detalles);
  return partes.length ? partes.join(' | ') : (datos?.error || porDefecto);
}

/** Pide un token nuevo con el refresh token (el access dura solo 30 minutos). */
async function renovarToken() {
  if (!refreshToken) return false;
  try {
    const res = await fetch(`${API}/auth/refresh/`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ refresh: refreshToken }) });
    const d = await leerJSON(res);
    if (!res.ok || !d.access) return false;
    token = d.access; localStorage.setItem('ath_token', token);
    if (d.refresh) { refreshToken = d.refresh; localStorage.setItem('ath_refresh', refreshToken); }
    return true;
  } catch { return false; }
}

/** fetch con el token puesto; si responde 401 intenta renovar y repite una vez. */
async function apiFetch(ruta, opciones = {}) {
  const enviar = () => fetch(`${API}${ruta}`, {
    ...opciones,
    headers: { 'Content-Type': 'application/json', ...(opciones.headers || {}), ...(token ? { Authorization: `Bearer ${token}` } : {}) }
  });
  let res = await enviar();
  if (res.status === 401 && token) {
    if (await renovarToken()) res = await enviar(); else cerrarSesion(false);
  }
  return res;
}

function cerrarSesion(avisarAlServidor = true) {
  if (avisarAlServidor && token && refreshToken) {    // invalida el refresh token en el servidor (blacklist)
    fetch(`${API}/auth/logout/`, { method: 'POST', headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${token}` }, body: JSON.stringify({ refresh: refreshToken }) }).catch(() => {});
  }
  ['ath_token', 'ath_refresh', 'ath_rol', 'ath_nombre'].forEach(k => localStorage.removeItem(k));
  token = refreshToken = rol = null; medicamentos = []; incidenteAbierto = null;
  clearInterval(temporizador);
  mostrarVista('auth');
}

// ------------------------------------------------------------------ 2. Cambio de vista
function mostrarVista(cual) {
  const esPaciente = cual === 'paciente', esProf = cual === 'profesional';
  $('vistaAuth').classList.toggle('hidden', cual !== 'auth');
  $('cabecera').classList.toggle('hidden', cual === 'auth');
  $('vistaPaciente').classList.toggle('hidden', !esPaciente);
  $('vistaProfesional').classList.toggle('hidden', !esProf);
  $('barraPanico').classList.toggle('hidden', !esPaciente);      // el pánico solo existe para el paciente
  document.body.classList.toggle('con-panico', esPaciente);
  if (cual !== 'auth') {
    $('nombreUsuario').textContent = localStorage.getItem('ath_nombre') || '';
    $('rolUsuario').textContent = { paciente: 'Paciente', medico: 'Médico', enfermero: 'Enfermería', admin: 'Administrador' }[rol] || '';
  }
}

function entrar() {
  if (rol !== 'paciente') { mostrarVista('profesional'); cargarIncidentes(); return; }   // médico, enfermería o admin: vista de solo lectura
  mostrarVista('paciente');
  $('fechaHoy').textContent = new Date().toLocaleDateString('es-CL', { weekday: 'long', day: 'numeric', month: 'long' });
  cargarMedicamentos(); cargarFicha(); cargarIncidenteAbierto();
  if ('Notification' in window && Notification.permission === 'default') Notification.requestPermission().catch(() => {});
  clearInterval(temporizador); temporizador = setInterval(revisarHora, 30000);
}

// ------------------------------------------------------------------ 3. Acceso
$('irRegistro').addEventListener('click', () => { $('bloqueLogin').classList.add('hidden'); $('bloqueRegistro').classList.remove('hidden'); $('regNombre').focus(); });
$('irLogin').addEventListener('click', () => { $('bloqueRegistro').classList.add('hidden'); $('bloqueLogin').classList.remove('hidden'); $('loginEmail').focus(); });

$('formLogin').addEventListener('submit', async e => {
  e.preventDefault();
  const msg = $('mensajeLogin'); msg.className = 'msg'; msg.textContent = 'Conectando con el servidor…';
  try {
    const res = await fetch(`${API}/auth/login/`, { method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ email: $('loginEmail').value.trim(), password: $('loginPassword').value }) });
    const d = await leerJSON(res);
    if (!res.ok) { msg.textContent = textoError(d, 'Correo o contraseña incorrectos.'); return; }
    token = d.access; refreshToken = d.refresh; rol = d.usuario?.rol || 'paciente';   // paciente | medico | enfermero | admin
    localStorage.setItem('ath_token', token); localStorage.setItem('ath_refresh', refreshToken);
    localStorage.setItem('ath_rol', rol); localStorage.setItem('ath_nombre', d.usuario?.nombre || '');
    msg.textContent = ''; $('formLogin').reset(); entrar();
  } catch { msg.textContent = 'No se pudo conectar con el servidor. Revisa tu internet.'; }
});

$('formRegistro').addEventListener('submit', async e => {
  e.preventDefault();
  const msg = $('mensajeRegistro'); msg.className = 'msg';
  if (!$('regTerminos').checked) { msg.textContent = 'Debes aceptar el tratamiento de datos para continuar.'; return; }
  try {
    const res = await fetch(`${API}/auth/registro/`, { method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ nombre: $('regNombre').value.trim(), email: $('regEmail').value.trim(), password: $('regPassword').value }) });
    const d = await leerJSON(res);
    if (!res.ok) { msg.textContent = textoError(d, 'No se pudo crear la cuenta.'); return; }
    $('formRegistro').reset(); $('irLogin').click();
    $('mensajeLogin').className = 'msg ok'; $('mensajeLogin').textContent = 'Cuenta creada. Ahora inicia sesión.';
  } catch { msg.textContent = 'No se pudo conectar con el servidor.'; }
});
$('btnSalir').addEventListener('click', () => cerrarSesion(true));

// ------------------------------------------------------------------ 4. Pastillero diario y alertas
/** "1+1/2" -> "1 ½";  "1/4" -> "¼";  "1" -> "1".  Devuelve también el valor numérico. */
const FRACCIONES = { '1/2': '½', '1/4': '¼', '3/4': '¾', '1/3': '⅓', '2/3': '⅔' };
function formatearDosis(texto) {
  const t = String(texto || '').trim().replace(',', '.');
  if (!t) return { texto: '', valor: 0 };
  let entero = 0, fraccion = '';
  if (t.includes('+')) { const [a, b] = t.split('+'); entero = Number(a); fraccion = b; }
  else if (t.includes('/')) fraccion = t;
  else { const n = Number(t); entero = Math.floor(n); if (n % 1) fraccion = Math.abs(n % 1 - .5) < .01 ? '1/2' : ''; }
  const [num, den] = fraccion ? fraccion.split('/').map(Number) : [0, 1];
  const valor = entero + (fraccion ? num / den : 0);
  const simbolo = FRACCIONES[fraccion] || (fraccion || '');
  const partes = [entero ? String(entero) : '', simbolo].filter(Boolean).join(' ');
  return { texto: partes, valor };
}
function cantidadEnPalabras(texto) {
  const { texto: t, valor } = formatearDosis(texto);
  return `${t} ${valor > 1 ? 'comprimidos' : 'comprimido'}`;
}

async function cargarMedicamentos() {
  const res = await apiFetch('/medicamentos/?page_size=100');
  const d = await leerJSON(res);
  if (!res.ok) { $('tomasHoy').innerHTML = `<p class="msg">${seguro(textoError(d, 'No se pudo cargar.'))}</p>`; return; }
  medicamentos = d.results || [];
  pintarTomasDeHoy(); pintarLista();
}

const hoyISO = () => new Date().toLocaleDateString('en-CA');            // AAAA-MM-DD en hora local
const horasDe = m => (m.horas && m.horas.length) ? m.horas : [String(m.horaProgramada).slice(0, 5)];
const vigente = m => m.activo && (!m.fechaFin || m.fechaFin >= hoyISO());     // dentro de su duración

/** Una fila por cada toma de hoy (si un medicamento se toma 3 veces, salen 3 filas). */
function tomasDelDia() {
  const dia = DIAS[new Date().getDay()], filas = [];
  medicamentos.filter(m => vigente(m) && (m.horarioSemanal || {})[dia]).forEach(m => {
    const horas = horasDe(m);
    horas.forEach((hora, i) => filas.push({ m, hora, n: i + 1, total: horas.length, dosis: m.horarioSemanal[dia],
      hecha: (m.horasConfirmadasHoy || []).includes(hora) }));
  });
  return filas.sort((a, b) => a.hora.localeCompare(b.hora));                  // orden cronológico
}

function pintarTomasDeHoy() {
  const filas = tomasDelDia();
  if (!filas.length) { $('tomasHoy').innerHTML = '<p>Hoy no tienes tomas programadas. 🎉</p>'; return; }
  $('tomasHoy').innerHTML = filas.map(f => `
    <article class="toma ${f.hecha ? 'hecha' : ''}">
      <div class="hora-texto">${seguro(f.hora)}</div>
      <div class="info"><strong>${seguro(f.m.nombre)}</strong> ${f.m.patologia ? `<span class="etiqueta">${seguro(f.m.patologia)}</span>` : ''}
        <div class="cantidad">${seguro(cantidadEnPalabras(f.dosis))}</div>
        <span class="suave">${seguro(f.m.unidadPastilla)}</span>
        <div class="orden">${f.total > 1 ? `Toma ${f.n} de ${f.total}` : ''}${f.m.fechaFin ? `${f.total > 1 ? ' · ' : ''}hasta el ${seguro(f.m.fechaFin.split('-').reverse().join('/'))}` : ''}</div></div>
      <div>${f.hecha ? '<span class="etiqueta">✓ Tomada</span>'
        : `<button class="btn" data-confirmar="${f.m.id}" data-hora="${seguro(f.hora)}" type="button">Confirmar toma</button>`}</div>
    </article>`).join('');
}

$('tomasHoy').addEventListener('click', async e => {
  const id = e.target.dataset?.confirmar; if (!id) return;
  e.target.disabled = true;
  const res = await apiFetch(`/medicamentos/${id}/confirmar/`, { method: 'POST', body: JSON.stringify({ hora: e.target.dataset.hora }) });
  if (res.status === 409) alert('Ya confirmaste esta toma hoy.');             // la API impide la doble dosis
  else if (!res.ok) { alert(textoError(await leerJSON(res), 'No se pudo registrar la toma.')); }
  await cargarMedicamentos();
});

/** Cada 30 s: ¿llegó la hora de alguna toma pendiente? Alerta visual + sonora + notificación del navegador. */
function revisarHora() {
  if (!$('alertaToma').classList.contains('hidden')) return;
  const ahora = new Date(), hora = ahora.toTimeString().slice(0, 5);
  const f = tomasDelDia().find(x => !x.hecha && x.hora === hora);
  if (!f) return;
  const m = f.m;
  $('alertaTitulo').textContent = `Es hora de: ${m.nombre}`;
  $('alertaDetalle').textContent = `Toma ${cantidadEnPalabras(f.dosis)} (${m.unidadPastilla}).`;
  $('alertaToma').classList.remove('hidden');
  pitido();
  if ('Notification' in window && Notification.permission === 'granted') new Notification('HealthTech by Athenea', { body: `Es hora de tomar ${m.nombre}` });
}
$('alertaOk').addEventListener('click', () => $('alertaToma').classList.add('hidden'));
function pitido() {                                    // sonido corto con Web Audio (sin archivos)
  try { const c = new (window.AudioContext || window.webkitAudioContext)(), o = c.createOscillator(); o.frequency.value = 880; o.connect(c.destination); o.start(); setTimeout(() => { o.stop(); c.close(); }, 400); } catch {}
}

// ------------------------------------------------------------------ 5. Tratamientos y ficha crítica
function pintarLista() {
  $('listaMedicamentos').innerHTML = medicamentos.length ? medicamentos.map(m => `
    <li><div class="fila"><span><strong>${seguro(m.nombre)}</strong> · ${seguro(m.unidadPastilla)} · ${horasDe(m).map(seguro).join(', ')}
      ${m.patologia ? `<span class="etiqueta">${seguro(m.patologia)}</span>` : ''}${m.fechaFin ? ` <span class="suave">hasta ${seguro(m.fechaFin.split('-').reverse().join('/'))}</span>` : ''}</span>
      <button class="btn btn-claro" data-borrar="${m.id}" type="button" aria-label="Eliminar ${seguro(m.nombre)}">Eliminar</button></div></li>`).join('')
    : '<li class="suave">Aún no tienes tratamientos.</li>';
}
$('listaMedicamentos').addEventListener('click', async e => {
  const id = e.target.dataset?.borrar; if (!id || !confirm('¿Eliminar este tratamiento?')) return;
  await apiFetch(`/medicamentos/${id}/`, { method: 'DELETE' }); cargarMedicamentos();
});

// Horas sugeridas según las veces al día (se pueden editar).
const HORAS_SUGERIDAS = { 1: ['08:00'], 2: ['08:00', '20:00'], 3: ['08:00', '14:00', '20:00'], 4: ['08:00', '12:00', '16:00', '20:00'] };
function pintarHorasToma() {
  const n = Number($('medVeces').value);
  $('horasToma').innerHTML = HORAS_SUGERIDAS[n].map((h, i) =>
    `<input type="time" id="hora-${i}" value="${h}" aria-label="Hora de la toma ${i + 1}" required>`).join('');
}
$('medVeces').addEventListener('change', pintarHorasToma);
pintarHorasToma();

$('formMedicamento').addEventListener('submit', async e => {
  e.preventDefault();
  const msg = $('mensajeMed'); msg.className = 'msg';
  const dias = ['lunes', 'martes', 'miercoles', 'jueves', 'viernes', 'sabado', 'domingo'];
  const porDia = Object.fromEntries(dias.map(d => [d, ($(`dia-${d}`).value || '').trim()]));
  // Si completó algún día en «Ajustar por día», se usa eso; si no, la misma dosis todos los días.
  const horarioSemanal = Object.values(porDia).some(Boolean) ? porDia : Object.fromEntries(dias.map(d => [d, $('medDosis').value.trim()]));
  const horas = [...$('horasToma').querySelectorAll('input')].map(i => i.value).filter(Boolean);
  const cuerpo = { nombre: $('medNombre').value.trim(), unidadPastilla: $('medUnidad').value.trim(), horas,
    patologia: $('medPatologia').value.trim(), periodicidad: 'semanal', horarioSemanal };
  const nDias = Number($('medDias').value);
  if (nDias > 0) {                                                       // duración: hoy + (n - 1) días
    const fin = new Date(); fin.setDate(fin.getDate() + nDias - 1);
    cuerpo.fechaFin = fin.toLocaleDateString('en-CA');
  }
  const res = await apiFetch('/medicamentos/', { method: 'POST', body: JSON.stringify(cuerpo) });
  const d = await leerJSON(res);
  if (!res.ok) { msg.textContent = textoError(d, 'No se pudo guardar.'); return; }
  $('formMedicamento').reset(); pintarHorasToma();
  msg.className = 'msg ok'; msg.textContent = 'Tratamiento guardado.';
  cargarMedicamentos();
});

const aLista = texto => texto.split(',').map(s => s.trim()).filter(Boolean);
async function cargarFicha() {
  const res = await apiFetch('/ficha/'); const f = await leerJSON(res); if (!res.ok) return;
  $('fichaGrupo').value = f.grupoSanguineo || ''; $('fichaAlergias').value = (f.alergias || []).join(', ');
  $('fichaCondiciones').value = (f.condiciones || []).join(', ');
  $('fichaContactoNombre').value = f.contactoNombre || ''; $('fichaContactoTel').value = f.contactoTelefono || '';
}
$('formFicha').addEventListener('submit', async e => {
  e.preventDefault();
  const msg = $('mensajeFicha'); msg.className = 'msg';
  const res = await apiFetch('/ficha/', { method: 'PUT', body: JSON.stringify({
    grupoSanguineo: $('fichaGrupo').value, alergias: aLista($('fichaAlergias').value), condiciones: aLista($('fichaCondiciones').value),
    contactoNombre: $('fichaContactoNombre').value.trim(), contactoTelefono: $('fichaContactoTel').value.trim() }) });
  const d = await leerJSON(res);
  if (!res.ok) { msg.textContent = textoError(d, 'No se pudo guardar la ficha.'); return; }
  msg.className = 'msg ok'; msg.textContent = 'Ficha guardada.';
});

// ------------------------------------------------------------------ 6. Botón de pánico (paciente)
async function cargarIncidenteAbierto() {
  const res = await apiFetch('/panico/?page_size=5'); const d = await leerJSON(res); if (!res.ok) return;
  incidenteAbierto = (d.results || []).find(x => x.estado === 'abierto') || null;
  $('btnPanico').textContent = incidenteAbierto ? '🚨 Ver mi emergencia' : '🚨 Emergencia';
}

$('btnPanico').addEventListener('click', () => {
  if (incidenteAbierto) { pintarEmergencia(incidenteAbierto); return; }
  $('dlgConfirmar').showModal();                                       // pide confirmación antes de activar
});
$('formPanico').addEventListener('submit', async e => {
  if (e.submitter?.value !== 'ok') return;                             // "Cancelar" solo cierra la ventana
  const res = await apiFetch('/panico/', { method: 'POST', body: JSON.stringify({ sintomaReportado: $('sintoma').value.trim() }) });
  const d = await leerJSON(res);
  if (!res.ok) { alert(textoError(d, 'No se pudo activar la emergencia. Llama al 131.')); return; }
  $('sintoma').value = ''; incidenteAbierto = d; $('btnPanico').textContent = '🚨 Ver mi emergencia';
  pintarEmergencia(d);
});

async function pintarEmergencia(ev) {
  $('enlaceSala').href = ev.salaUrl;
  const rf = await apiFetch('/ficha/'); const f = await leerJSON(rf);
  $('emFicha').innerHTML = rf.ok ? htmlFicha(f) : '<p class="suave">Sin ficha.</p>';
  $('emMedicacion').innerHTML = htmlMedicacion(ev.snapshotMedicacion);
  if (!$('dlgEmergencia').open) $('dlgEmergencia').showModal();
}
$('btnCerrarVentana').addEventListener('click', () => $('dlgEmergencia').close());
$('btnCerrarIncidente').addEventListener('click', async () => {
  if (!incidenteAbierto || !confirm('¿Cerrar el incidente? Un profesional dejará de ver tus datos.')) return;
  const res = await apiFetch(`/panico/${incidenteAbierto.id}/cerrar/`, { method: 'POST' });
  if (res.ok) { incidenteAbierto = null; $('btnPanico').textContent = '🚨 Emergencia'; $('dlgEmergencia').close(); }
});

/** Bloques HTML compartidos por la vista del paciente y la del profesional. */
function htmlFicha(f) {
  const lista = a => (a && a.length) ? a.map(seguro).join(', ') : 'Sin datos';
  return `<p><strong>Grupo sanguíneo:</strong> ${seguro(f.grupoSanguineo || 'Sin datos')}</p>
    <p><strong>Alergias:</strong> ${lista(f.alergias)}</p><p><strong>Condiciones:</strong> ${lista(f.condiciones)}</p>
    <p><strong>Contacto:</strong> ${seguro(f.contactoNombre || 'Sin datos')} ${seguro(f.contactoTelefono || '')}</p>`;
}
function htmlMedicacion(s) {
  const meds = s?.medicamentos || [], tomas = s?.tomasUltimas24h || [];
  const filaMed = m => `<li>${seguro((m.horas && m.horas.length ? m.horas : [m.hora]).join(', '))} · <strong>${seguro(m.nombre)}</strong> ${seguro(m.unidad)}${m.patologia ? ` (${seguro(m.patologia)})` : ''}${m.dosisHoy ? ` — hoy: ${seguro(cantidadEnPalabras(m.dosisHoy))}` : ''}</li>`;
  const filaToma = t => `<li>${seguro(new Date(t.fechaHora).toLocaleString('es-CL'))} · ${seguro(t.medicamento)} (${seguro(t.estado)})</li>`;
  return `<ul class="lista">${meds.length ? meds.map(filaMed).join('') : '<li class="suave">Sin medicamentos activos.</li>'}</ul>
    <p class="suave" style="margin-bottom:4px">Tomas de las últimas 24 h:</p>
    <ul class="lista">${tomas.length ? tomas.map(filaToma).join('') : '<li class="suave">Ninguna registrada.</li>'}</ul>`;
}

// ------------------------------------------------------------------ 7. Panel del profesional (solo lectura)
async function cargarIncidentes() {
  const lista = $('listaIncidentes');
  const res = await apiFetch('/panico/?page_size=50'); const d = await leerJSON(res);
  if (!res.ok) { lista.innerHTML = `<li class="msg">${seguro(textoError(d, 'No se pudo cargar.'))}</li>`; return; }
  const filas = d.results || [];
  lista.innerHTML = filas.length ? filas.map(i => `
    <li><div class="fila"><span><strong>${seguro(i.paciente)}</strong><br><span class="suave">${seguro(new Date(i.fechaActivacion).toLocaleString('es-CL'))}${i.sintomaReportado ? ' · ' + seguro(i.sintomaReportado) : ''}</span></span>
    <button class="btn" data-ver="${i.id}" type="button">Ver</button></div></li>`).join('')
    : '<li class="suave">No hay incidentes abiertos.</li>';
}
$('btnActualizarIncidentes').addEventListener('click', cargarIncidentes);
$('listaIncidentes').addEventListener('click', async e => {
  const id = e.target.dataset?.ver; if (!id) return;
  const res = await apiFetch(`/panico/${id}/`); const d = await leerJSON(res);
  if (!res.ok) { $('detalleIncidente').innerHTML = `<p class="msg">${seguro(textoError(d, 'El incidente ya no está disponible.'))}</p>`; cargarIncidentes(); return; }
  $('detalleIncidente').innerHTML = `<h3>${seguro(d.paciente)}</h3>
    <p class="suave">${seguro(d.sintomaReportado || 'Sin síntoma indicado')}</p>
    <div class="caja"><h3>Ficha crítica</h3>${htmlFicha(d.ficha)}</div>
    <div class="caja"><h3>Medicación</h3>${htmlMedicacion(d.snapshotMedicacion)}</div>
    <a class="btn btn-ancho" href="${seguro(d.salaUrl)}" target="_blank" rel="noopener noreferrer">🎥 Entrar a la sala de teleorientación</a>
    <p class="aviso">Vista de solo lectura. Esta consulta quedó registrada en la auditoría.</p>`;
});

// ------------------------------------------------------------------ Arranque
if (token && rol) entrar(); else mostrarVista('auth');
