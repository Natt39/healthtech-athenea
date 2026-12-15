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
  if (rol !== 'paciente') {                                      // médico, enfermería o admin: panel profesional
    mostrarVista('profesional');
    $('tabAgenda').classList.toggle('hidden', rol !== 'medico');           // la agenda es solo del médico
    mostrarTab(rol === 'medico' ? 'Agenda' : 'Pacientes');
    cargarIncidentes(); buscarPacientes(''); if (rol === 'medico') cargarAgenda();
    return;
  }
  mostrarVista('paciente');
  $('fechaHoy').textContent = new Date().toLocaleDateString('es-CL', { weekday: 'long', day: 'numeric', month: 'long' });
  mostrarTabPaciente('Hoy');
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
const UNIDADES = ['mg', 'ml', 'puff'];                          // tipos de dosis que indica el médico
const esUnidad = u => UNIDADES.includes(String(u || '').trim().toLowerCase());
/** Con unidad MG, ML o PUFF: «500 mg», «2 puff». Tratamientos antiguos: «1 comprimido». */
function cantidadEnPalabras(texto, unidad) {
  if (esOtro(unidad)) return `${String(texto || '').trim().replace(',', '.')} ${nombreOtro(unidad)}`;
  if (esUnidad(unidad)) {
    const u = String(unidad).trim().toLowerCase(), crudo = String(texto || '').trim().replace(',', '.');
    return `${/^\d+(\.\d+)?$/.test(crudo) ? crudo : formatearDosis(texto).texto} ${u}`;
  }
  const { texto: t, valor } = formatearDosis(texto);
  return `${t} ${valor > 1 ? 'comprimidos' : 'comprimido'}`;
}
const esOtro = u => /^otro:/i.test(String(u || '').trim());
const nombreOtro = u => String(u || '').replace(/^otro:\s*/i, '').trim();
const etiquetaUnidad = u => esOtro(u) ? nombreOtro(u) : String(u || '');
const unidadLegada = u => (esUnidad(u) || esOtro(u)) ? '' : String(u || '');

async function cargarMedicamentos() {
  const res = await apiFetch('/medicamentos/?page_size=100');
  const d = await leerJSON(res);
  if (!res.ok) { $('tomasHoy').innerHTML = `<p class="msg">${seguro(textoError(d, 'No se pudo cargar.'))}</p>`; return; }
  medicamentos = d.results || [];
  pintarTomasDeHoy(); pintarLista(); pintarHistorialTratamientos(); cargarHistorialTomas();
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
  const pend = filas.filter(f => !f.hecha).length;
  $('contadorHoy').textContent = pend; $('contadorHoy').classList.toggle('hidden', !pend);
  if (!filas.length) { $('tomasHoy').innerHTML = '<p>Hoy no tienes tomas programadas. 🎉</p>'; return; }
  $('tomasHoy').innerHTML = filas.map(f => `
    <article class="toma ${f.hecha ? 'hecha' : ''}">
      <div class="hora-texto">${seguro(f.hora)}</div>
      <div class="info"><strong>${seguro(f.m.nombre)}</strong> ${f.m.patologia ? `<span class="etiqueta">${seguro(f.m.patologia)}</span>` : ''}
        <div class="cantidad">${seguro(cantidadEnPalabras(f.dosis, f.m.unidadPastilla))}</div>
        <span class="suave">${seguro(unidadLegada(f.m.unidadPastilla))}</span>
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

/** Cada 30 s: ¿llegó la hora de alguna toma pendiente? Alerta visual + sonora + notificación del navegador.
 *  Si el paciente no aprieta "Entendido", la alerta se repite cada 15 min (máx. 3 h) mientras la app esté abierta. */
const REPETIR_MIN = 15, MAX_MIN = 180;
const alertaEstado = { clave: null, ronda: -1, entendidas: new Set() };
const minutosDesde = hora => { const a = new Date(); const [h, mi] = hora.split(':').map(Number); return (a.getHours() * 60 + a.getMinutes()) - (h * 60 + mi); };
function revisarHora() {
  const visible = !$('alertaToma').classList.contains('hidden');
  const pend = tomasDelDia().filter(x => !x.hecha && x.hora && minutosDesde(x.hora) >= 0 && minutosDesde(x.hora) <= MAX_MIN);
  if (visible) {                                   // ¿se confirmó la toma desde la lista? entonces se cierra sola
    if (!pend.some(x => `${x.m.id}|${x.hora}` === alertaEstado.clave)) { $('alertaToma').classList.add('hidden'); alertaEstado.clave = null; }
  }
  const f = pend.find(x => !alertaEstado.entendidas.has(`${x.m.id}|${x.hora}`) && (!visible || `${x.m.id}|${x.hora}` === alertaEstado.clave));
  if (!f) return;
  const clave = `${f.m.id}|${f.hora}`, ronda = Math.floor(minutosDesde(f.hora) / REPETIR_MIN);
  if (clave === alertaEstado.clave && ronda <= alertaEstado.ronda && !$('alertaToma').classList.contains('hidden')) return;
  alertaEstado.clave = clave; alertaEstado.ronda = ronda;
  const m = f.m;
  $('alertaTitulo').textContent = `Es hora de: ${m.nombre}`;
  $('alertaDetalle').textContent = `Toma ${cantidadEnPalabras(f.dosis, m.unidadPastilla)}${unidadLegada(m.unidadPastilla) ? ` (${m.unidadPastilla})` : ''}.` + (ronda > 0 ? ` Recordatorio n.º ${ronda}: aún no confirmas.` : '');
  $('alertaToma').classList.remove('hidden');
  pitido();
  if ('Notification' in window && Notification.permission === 'granted') new Notification('HealthTech by Athenea', { body: `Es hora de tomar ${m.nombre}` });
}
$('alertaOk').addEventListener('click', () => {
  if (alertaEstado.clave) alertaEstado.entendidas.add(alertaEstado.clave);   // "Entendido" detiene las repeticiones de esta toma
  $('alertaToma').classList.add('hidden');
});
/** Alarmas en el calendario del celular: genera un archivo .ics con un evento recurrente y una alerta por cada hora de toma.
 *  Un sitio web no puede sonar en segundo plano; el calendario del teléfono sí (alerta con sonido a la hora exacta). */
const ICS_DIA = { domingo: 'SU', lunes: 'MO', martes: 'TU', miercoles: 'WE', jueves: 'TH', viernes: 'FR', sabado: 'SA' };
const icsTexto = t => String(t ?? '').replace(/\\/g, '\\\\').replace(/;/g, '\\;').replace(/,/g, '\\,').replace(/\r?\n/g, '\\n');
const icsFecha = (d, hora) => `${d.getFullYear()}${String(d.getMonth() + 1).padStart(2, '0')}${String(d.getDate()).padStart(2, '0')}T${hora.replace(':', '')}00`;
function generarICS(lista, ahora = new Date()) {
  const lineas = ['BEGIN:VCALENDAR', 'VERSION:2.0', 'PRODID:-//HealthTech by Athenea//Pastillero//ES', 'CALSCALE:GREGORIAN', 'METHOD:PUBLISH'];
  const sello = ahora.toISOString().replace(/[-:]/g, '').replace(/\.\d{3}/, '');
  let eventos = 0;
  lista.filter(vigente).forEach(m => {
    const semana = m.horarioSemanal || {};
    const dias = DIAS.filter(d => semana[d]);
    if (!dias.length) return;
    let inicio = null;                                                   // primer día desde hoy en que toca tomar
    for (let i = 0; i < 7 && !inicio; i++) { const d = new Date(ahora); d.setDate(d.getDate() + i); if (semana[DIAS[d.getDay()]]) inicio = d; }
    horasDe(m).forEach((hora, i) => {
      const fin = new Date(2000, 0, 1, Number(hora.slice(0, 2)), Number(hora.slice(3, 5)) + 15);
      const horaFin = `${String(fin.getHours()).padStart(2, '0')}:${String(fin.getMinutes()).padStart(2, '0')}`;
      const hasta = m.fechaFin ? `;UNTIL=${m.fechaFin.replace(/-/g, '')}T235959` : '';
      const dosis = cantidadEnPalabras(Object.values(semana).find(Boolean), m.unidadPastilla);
      lineas.push('BEGIN:VEVENT', `UID:athenea-${m.id}-${i}-${hora.replace(':', '')}@healthtech-athenea`, `DTSTAMP:${sello}`,
        `DTSTART:${icsFecha(inicio, hora)}`, `DTEND:${icsFecha(inicio, horaFin)}`,
        `RRULE:FREQ=WEEKLY;BYDAY=${dias.map(d => ICS_DIA[d]).join(',')}${hasta}`,
        `SUMMARY:${icsTexto(`💊 Tomar ${m.nombre}`)}`, `DESCRIPTION:${icsTexto(`Toma ${dosis}${unidadLegada(m.unidadPastilla) ? ` (${m.unidadPastilla})` : ''}. Confírmala en HealthTech by Athenea.`)}`,
        'BEGIN:VALARM', 'ACTION:AUDIO', 'TRIGGER:PT0S', 'END:VALARM',
        'BEGIN:VALARM', 'ACTION:DISPLAY', `DESCRIPTION:${icsTexto(`Es hora de tomar ${m.nombre}`)}`, 'TRIGGER:PT0S', 'END:VALARM', 'END:VEVENT');
      eventos++;
    });
  });
  lineas.push('END:VCALENDAR');
  return { ics: lineas.join('\r\n') + '\r\n', eventos };
}
$('btnAlarmas').addEventListener('click', () => {
  const { ics, eventos } = generarICS(medicamentos);
  if (!eventos) { $('mensajeAlarmas').textContent = 'No tienes tratamientos vigentes para crear alarmas.'; return; }
  const url = URL.createObjectURL(new Blob([ics], { type: 'text/calendar;charset=utf-8' }));
  const a = document.createElement('a'); a.href = url; a.download = 'alarmas-athenea.ics'; document.body.appendChild(a); a.click(); a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 10000);
  $('mensajeAlarmas').textContent = `Listo: ${eventos} alarma(s). Si se abre el calendario, toca «Agregar todo». Se repiten según tu tratamiento.`;
});
function pitido() {                                    // sonido corto con Web Audio (sin archivos)
  try { const c = new (window.AudioContext || window.webkitAudioContext)(), o = c.createOscillator(); o.frequency.value = 880; o.connect(c.destination); o.start(); setTimeout(() => { o.stop(); c.close(); }, 400); } catch {}
}

// ------------------------------------------------------------------ 5. Tratamientos y ficha crítica
const fechaCL = iso => String(iso || '').split('-').reverse().join('/');
/** Editor de horarios: lo usan el paciente (sus tomas) y enfermería (las de un paciente). El médico no lo necesita. */
function htmlEditorHoras(m, modo) {
  const fila = h => `<span class="hora-fila"><input type="time" value="${seguro(h)}" aria-label="Hora de toma"><button class="btn btn-claro" data-quitar-hora type="button" aria-label="Quitar esta hora">✕</button></span>`;
  return `<div class="editor-horas" data-med="${m.id}" data-modo="${modo}">
    <div class="horas">${horasDe(m).map(fila).join('')}</div>
    <div class="acciones"><button class="btn btn-claro" data-add-hora type="button">＋ Agregar hora</button>
      <button class="btn" data-guardar-horas type="button">Guardar horarios</button></div>
    <p class="msg" role="status" aria-live="polite"></p></div>`;
}
document.addEventListener('click', async e => {
  const ed = e.target.closest?.('.editor-horas'); if (!ed) return;
  const caja = ed.querySelector('.horas'), msg = ed.querySelector('.msg');
  if (e.target.matches('[data-quitar-hora]')) {
    if (caja.children.length > 1) e.target.closest('.hora-fila').remove(); else { msg.className = 'msg'; msg.textContent = 'Debe quedar al menos una hora.'; }
  } else if (e.target.matches('[data-add-hora]')) {
    if (caja.children.length >= 6) { msg.className = 'msg'; msg.textContent = 'Máximo 6 tomas por día.'; return; }
    caja.insertAdjacentHTML('beforeend', '<span class="hora-fila"><input type="time" value="12:00" aria-label="Hora de toma"><button class="btn btn-claro" data-quitar-hora type="button" aria-label="Quitar esta hora">✕</button></span>');
  } else if (e.target.matches('[data-guardar-horas]')) {
    const horas = [...caja.querySelectorAll('input')].map(i => i.value).filter(Boolean);
    const url = ed.dataset.modo === 'enfermeria' ? `/pacientes/${pacienteActual.id}/tratamientos/${ed.dataset.med}/` : `/medicamentos/${ed.dataset.med}/`;
    const res = await apiFetch(url, { method: 'PATCH', body: JSON.stringify({ horas }) }); const d = await leerJSON(res);
    if (!res.ok) { msg.className = 'msg'; msg.textContent = textoError(d, 'No se pudieron guardar los horarios.'); return; }
    if (ed.dataset.modo === 'enfermeria') { await verPaciente(pacienteActual.id); } else { await cargarMedicamentos(); }
    document.querySelectorAll(`.editor-horas[data-med="${ed.dataset.med}"] .msg`).forEach(x => { x.className = 'msg ok'; x.textContent = 'Horarios guardados.'; });
  }
});
function pintarLista() {
  const lista = medicamentos.filter(m => m.activo);              // los eliminados salen de aquí pero siguen en el historial
  $('listaMedicamentos').innerHTML = lista.length ? lista.map(m => `
    <li><div class="fila"><span><strong>${seguro(m.nombre)}</strong>${unidadLegada(m.unidadPastilla) ? ' · ' + seguro(m.unidadPastilla) : ''} · ${horasDe(m).map(seguro).join(', ')}
      ${m.patologia ? `<span class="etiqueta">${seguro(m.patologia)}</span>` : ''}${m.fechaFin ? ` <span class="suave">hasta ${seguro(fechaCL(m.fechaFin))}</span>` : ' <span class="suave">sin fecha de término</span>'}</span>
      ${vigente(m)
        ? '<span class="etiqueta">En curso</span>'
        : `<button class="btn btn-claro" data-borrar="${m.id}" type="button" aria-label="Eliminar ${seguro(m.nombre)}">Eliminar</button>`}</div>
      <details class="plegable"><summary>⏰ Cambiar horarios</summary>${htmlEditorHoras(m, 'paciente')}</details>
      ${vigente(m) ? '<div class="suave">No se puede eliminar mientras esté en curso.</div>' : ''}</li>`).join('')
    : '<li class="suave">Aún no tienes tratamientos. Tu médico los indicará.</li>';
}
$('listaMedicamentos').addEventListener('click', async e => {
  const id = e.target.dataset?.borrar; if (!id || !confirm('¿Eliminar este tratamiento de tu lista? Quedará guardado en tu historial.')) return;
  const res = await apiFetch(`/medicamentos/${id}/`, { method: 'DELETE' });
  if (!res.ok) alert(textoError(await leerJSON(res), 'No se pudo eliminar el tratamiento.'));
  cargarMedicamentos();
});

/** Historial: tratamientos terminados (también los eliminados) y tomas registradas, agrupadas por día. */
function pintarHistorialTratamientos() {
  const terminados = medicamentos.filter(m => !vigente(m));
  $('listaHistorialTrat').innerHTML = terminados.length ? terminados.map(m => `
    <li><strong>${seguro(m.nombre)}</strong> · ${seguro(m.unidadPastilla)} · ${horasDe(m).map(seguro).join(', ')}
      ${m.patologia ? `<span class="etiqueta">${seguro(m.patologia)}</span>` : ''}
      <span class="etiqueta">${m.activo ? 'Finalizado' : 'Eliminado de mi lista'}</span>
      ${m.fechaFin ? `<div class="suave">Terminó el ${seguro(fechaCL(m.fechaFin))}</div>` : ''}</li>`).join('')
    : '<li class="suave">Aún no tienes tratamientos terminados.</li>';
}
async function cargarHistorialTomas() {
  const res = await apiFetch('/tomas/?page_size=100');
  const d = await leerJSON(res);
  if (!res.ok) { $('listaHistorialTomas').innerHTML = `<p class="msg">${seguro(textoError(d, 'No se pudo cargar el historial.'))}</p>`; return; }
  const tomas = d.results || [];
  if (!tomas.length) { $('listaHistorialTomas').innerHTML = '<p class="suave">Aún no hay tomas registradas.</p>'; return; }
  const porDia = {};
  tomas.forEach(t => { const f = new Date(t.fechaHora); const dia = f.toLocaleDateString('es-CL', { weekday: 'long', day: '2-digit', month: '2-digit', year: 'numeric' });
    (porDia[dia] = porDia[dia] || []).push({ ...t, hora: f.toTimeString().slice(0, 5) }); });
  $('listaHistorialTomas').innerHTML = Object.entries(porDia).map(([dia, lista]) => `
    <h4 style="margin:12px 0 6px;text-transform:capitalize">${seguro(dia)}</h4>
    <ul class="lista">${lista.map(t => `<li>${seguro(t.hora)} · <strong>${seguro(t.medicamentoNombre)}</strong>
      ${t.dosis ? ` · ${seguro(cantidadEnPalabras(t.dosis, t.medicamentoUnidad))}` : ''} <span class="etiqueta">${t.estado === 'tomada' ? '✓ Tomada' : 'Omitida'}</span></li>`).join('')}</ul>`).join('')
    + (d.next ? '<p class="suave">Se muestran las últimas 100 tomas.</p>' : '');
}

// Horas sugeridas según las veces al día (las usa el médico al indicar un tratamiento).
const HORAS_SUGERIDAS = { 1: ['08:00'], 2: ['08:00', '20:00'], 3: ['08:00', '14:00', '20:00'], 4: ['08:00', '12:00', '16:00', '20:00'] };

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
  const filaMed = m => `<li>${seguro((m.horas && m.horas.length ? m.horas : [m.hora]).join(', '))} · <strong>${seguro(m.nombre)}</strong> ${seguro(etiquetaUnidad(m.unidad))}${m.patologia ? ` (${seguro(m.patologia)})` : ''}${m.dosisHoy ? ` — hoy: ${seguro(cantidadEnPalabras(m.dosisHoy, m.unidad))}` : ''}</li>`;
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
  const f = d.ficha || {}, lista = x => (x && x.length) ? x.map(seguro).join(', ') : 'Sin datos';
  const meds = d.snapshotMedicacion?.medicamentos || [];
  $('detalleIncidente').innerHTML = `<div class="cabecera-paciente"><h3>🚨 ${seguro(d.paciente)}</h3>
      <p style="margin:4px 0 0"><strong>Dice:</strong> ${seguro(d.sintomaReportado || 'Sin síntoma indicado')}</p></div>
    <a class="paso paso-verde" href="${seguro(d.salaUrl)}" target="_blank" rel="noopener noreferrer"><span class="num">🎥</span><span>Entrar a la videollamada<small>Se abre en otra pestaña. Permite cámara y micrófono.</small></span></a>
    <div class="datos-clave">
      <div class="dato alerta"><b>⚠️ Alergias</b><span>${lista(f.alergias)}</span></div>
      <div class="dato"><b>🩸 Grupo sanguíneo</b><span>${seguro(f.grupoSanguineo || 'Sin datos')}</span></div>
      <div class="dato"><b>📞 Contacto</b><span>${seguro(f.contactoNombre || 'Sin datos')} ${seguro(f.contactoTelefono || '')}</span></div>
      <div class="dato"><b>🩺 Condiciones</b><span>${lista(f.condiciones)}</span></div>
    </div>
    <details class="plegable"><summary>💊 Medicación (${meds.length})</summary>${htmlMedicacion(d.snapshotMedicacion)}</details>
    <p class="aviso">Solo lectura. Esta consulta quedó registrada en la auditoría.</p>`;
});

/** Pestañas del paciente: una sola cosa a la vez en pantalla. */
function mostrarTabPaciente(nombre) {
  ['Hoy', 'Trat', 'Ficha', 'Hist'].forEach(t => {
    $('panelp' + t).classList.toggle('hidden', t !== nombre);
    $('tabp' + t).classList.toggle('btn-claro', t !== nombre);
  });
  window.scrollTo({ top: 0 });
}
document.querySelectorAll('[data-tabp]').forEach(b => b.addEventListener('click', () => mostrarTabPaciente(b.dataset.tabp)));

/** Pestañas del panel profesional: cada una conserva el diseño de dos tarjetas. */
function mostrarTab(nombre) {
  ['Agenda', 'Pacientes', 'Incidentes'].forEach(t => {
    $('panel' + t).classList.toggle('hidden', t !== nombre);
    $('tab' + t).classList.toggle('btn-claro', t !== nombre);
  });
}
document.querySelectorAll('[data-tab]').forEach(b => b.addEventListener('click', () => {
  mostrarTab(b.dataset.tab);
  if (b.dataset.tab === 'Incidentes') cargarIncidentes();
  if (b.dataset.tab === 'Agenda') cargarAgenda();
}));

// Ojo para ver la contraseña (evita errores al escribirla)
document.querySelectorAll('[data-ojo]').forEach(b => b.addEventListener('click', () => {
  const campo = $(b.dataset.ojo), ver = campo.type === 'password';
  campo.type = ver ? 'text' : 'password'; b.textContent = ver ? '🙈' : '👁️';
  b.setAttribute('aria-pressed', String(ver)); b.setAttribute('aria-label', ver ? 'Ocultar contraseña' : 'Mostrar contraseña');
}));

// ------------------------------------------------------------------ 8. Pacientes, tratamientos y agenda (profesional)
const fmtFecha = f => new Date(f).toLocaleString('es-CL', { weekday: 'short', day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit' });
let pacienteActual = null;

async function buscarPacientes(texto) {
  const lista = $('listaPacientes');
  const res = await apiFetch('/pacientes/?search=' + encodeURIComponent(texto)); const d = await leerJSON(res);
  if (!res.ok) { lista.innerHTML = `<li class="msg">${seguro(textoError(d, 'No se pudo buscar.'))}</li>`; return; }
  const filas = Array.isArray(d) ? d : [];
  lista.innerHTML = filas.length ? filas.map(p => `<li><div class="fila"><span><strong>${seguro(p.nombre)}</strong>${p.emergenciaAbierta ? ' <span class="etiqueta" style="background:var(--emergencia);color:#fff">🚨 Emergencia</span>' : ''}<br><span class="suave">${seguro(p.email)}</span></span>
    <button class="btn" data-paciente="${p.id}" type="button">Ver ficha</button></div></li>`).join('') : '<li class="suave">Sin resultados.</li>';
}
$('formBuscar').addEventListener('submit', e => { e.preventDefault(); buscarPacientes($('buscaPaciente').value.trim()); });
$('listaPacientes').addEventListener('click', e => { const id = e.target.dataset?.paciente; if (id) verPaciente(id); });

async function verPaciente(id) {
  const caja = $('fichaPaciente'); caja.innerHTML = '<p class="suave">Cargando…</p>';
  if (!$('dlgPaciente').open) $('dlgPaciente').showModal();
  const res = await apiFetch(`/pacientes/${id}/`); const d = await leerJSON(res);
  if (!res.ok) { caja.innerHTML = `<p class="msg">${seguro(textoError(d, 'No se pudo cargar la ficha.'))}</p>`; return; }
  pacienteActual = d;
  const dia = s => (s.horas && s.horas.length ? s.horas : []).join(', ');
  const puedeHorario = rol === 'enfermero' || rol === 'admin', puedeIndicar = rol === 'medico' || rol === 'admin';
  const dosisDe = m => { const v = Object.values(m.horarioSemanal || {}).find(Boolean); return v ? cantidadEnPalabras(v, m.unidadPastilla) : ''; };
  const vecesDe = m => { const n = (m.horas || []).length; return n ? `${n} ${n === 1 ? 'vez' : 'veces'} al día` : ''; };
  const trat = d.tratamientos.map(m => `<li><strong>${seguro(m.nombre)}</strong>${unidadLegada(m.unidadPastilla) ? ' ' + seguro(m.unidadPastilla) : ''}${m.patologia ? ` · ${seguro(m.patologia)}` : ''}<br>${seguro([dosisDe(m), vecesDe(m)].filter(Boolean).join(' · '))}${puedeHorario ? ` <span class="suave">(${seguro((m.horas || []).join(', '))})</span>` : ''}<br><span class="suave">${m.activo ? (m.fechaFin ? 'Hasta ' + seguro(m.fechaFin) : 'Continuo') : 'Archivado'}</span>${puedeHorario && m.activo ? `<details class="plegable"><summary>⏰ Cambiar horarios</summary>${htmlEditorHoras(m, 'enfermeria')}</details>` : ''}</li>`).join('');
  const tomas = d.tomas.map(t => `<li>${seguro(new Date(t.fechaHora).toLocaleString('es-CL'))} · ${seguro(t.medicamento)} (${seguro(t.estado)})</li>`).join('');
  const ahora = Date.now();
  const futuras = d.citas.filter(c => c.estado === 'programada' && new Date(c.fechaHora) >= ahora);
  const pasadas = d.citas.filter(c => !futuras.includes(c)).reverse();
  const fc = c => `<li>${seguro(fmtFecha(c.fechaHora))} · ${seguro(c.motivo)}<br><span class="suave">${seguro(c.estado)}${c.profesionalNombre ? ' · ' + seguro(c.profesionalNombre) : ''}</span></li>`;
  const inc = d.incidentes.map(i => `<li>${seguro(new Date(i.fechaActivacion).toLocaleString('es-CL'))} · ${seguro(i.sintomaReportado || 'Sin síntoma')}<br><span class="suave">${seguro(i.estado)}</span></li>`).join('');
  const lista = (items, vacio) => `<ul class="lista">${items || `<li class="suave">${vacio}</li>`}</ul>`;
  const proxima = futuras.slice().sort((x, y) => new Date(x.fechaHora) - new Date(y.fechaHora))[0];
  caja.innerHTML = `<h3 id="tituloPaciente">${seguro(d.nombre)}</h3><p class="suave">${seguro(d.email)}</p>
    <div class="caja" style="border-left:6px solid var(--primario,#4b3fd6)"><h3>Próxima cita</h3>${proxima ? `<p><strong>${seguro(fmtFecha(proxima.fechaHora))}</strong><br>Motivo: ${seguro(proxima.motivo)}</p>` : '<p class="suave">Sin cita programada.</p>'}</div>
    <div class="caja"><h3>Ficha crítica</h3>${htmlFicha(d.ficha)}</div>
    <div class="caja"><h3>Tratamientos</h3>${lista(trat, 'Sin tratamientos.')}</div>
    ${puedeIndicar ? `<div class="caja"><h3>Indicar tratamiento</h3>
      <form id="formTratPaciente" novalidate>
        <div class="campo"><label for="tpNombre">Medicamento</label><input id="tpNombre" type="text" placeholder="Ej: Amoxicilina" required></div>
        <div class="campo"><label for="tpPatologia">Patología (opcional)</label><input id="tpPatologia" type="text" placeholder="Ej: Rinosinusitis"></div>
        <div class="campo"><label for="tpDosis">Dosis por toma</label>
          <div class="dosis-unidad"><input id="tpDosis" type="text" inputmode="decimal" placeholder="Ej: 500" required>
            <select id="tpUnidad" aria-label="Tipo de medicamento">${UNIDADES.map(u => `<option value="${u}">${u.toUpperCase()}</option>`).join('')}<option value="otro">Otro…</option></select></div>
          <input id="tpOtro" class="hidden" type="text" maxlength="30" placeholder="¿Cuál? Ej: gotas, comprimidos" aria-label="Otro tipo de dosis" style="margin-top:8px"></div>
        <div class="campo"><label for="tpVeces">Veces al día</label>
          <select id="tpVeces"><option value="1">1 vez al día</option><option value="2">2 veces al día</option><option value="3">3 veces al día</option><option value="4">4 veces al día</option></select></div>
        <div class="campo"><label for="tpDias">Duración del tratamiento</label>
          <select id="tpDias"><option value="">Elige la duración…</option><option value="3">3 días</option><option value="5">5 días</option><option value="7">7 días</option><option value="15">15 días</option><option value="21">21 días</option><option value="permanente">Permanente (continuo)</option><option value="otro">Otro…</option></select>
          <input id="tpDiasOtro" class="hidden" type="number" min="1" max="365" inputmode="numeric" placeholder="Número de días (1 a 365)" aria-label="Otra duración en días" style="margin-top:8px"></div>
        <button class="btn btn-ancho" type="submit">Indicar tratamiento</button>
        <p id="mensajeTrat" class="msg" role="status" aria-live="polite"></p>
      </form></div>` : ''}
    <div class="caja"><h3>Consultas pasadas</h3>${lista(pasadas.map(fc).join(''), 'Sin consultas anteriores.')}</div>
    <div class="caja"><h3>Próximas citas</h3>${lista(futuras.map(fc).join(''), 'Sin citas programadas.')}</div>
    ${rol === 'medico' || rol === 'admin' ? `<div class="caja"><h3>Agendar cita</h3>
      <form id="formCita" novalidate>
        <div class="campo"><label for="citaFecha">Fecha y hora</label><input id="citaFecha" type="datetime-local" required></div>
        <div class="campo"><label for="citaMotivo">Motivo</label><input id="citaMotivo" type="text" maxlength="200" required></div>
        <button class="btn btn-ancho" type="submit">Agendar</button>
        <p id="mensajeCita" class="msg" role="status" aria-live="polite"></p>
      </form></div>` : ''}
    <div class="caja"><h3>Últimas tomas</h3>${lista(tomas, 'Sin tomas registradas.')}</div>
    <div class="caja"><h3>Incidentes de emergencia</h3>${lista(inc, 'Ninguno.')}</div>
    <p class="aviso">Solo lectura, salvo indicar tratamientos y agendar citas. Esta consulta quedó registrada en la auditoría.</p>`;
}

document.addEventListener('change', e => {
  if (e.target.id === 'tpDias') { $('tpDiasOtro').classList.toggle('hidden', e.target.value !== 'otro'); if (e.target.value === 'otro') $('tpDiasOtro').focus(); return; }
  if (e.target.id !== 'tpUnidad') return;
  $('tpOtro').classList.toggle('hidden', e.target.value !== 'otro');
  if (e.target.value === 'otro') $('tpOtro').focus();
});
document.addEventListener('submit', async e => {
  if (e.target.id === 'formTratPaciente') {
    e.preventDefault();
    const msg = $('mensajeTrat'); msg.textContent = '';
    const dosis = $('tpDosis').value.trim().replace(',', '.');
    const horarioSemanal = Object.fromEntries(['lunes', 'martes', 'miercoles', 'jueves', 'viernes', 'sabado', 'domingo'].map(x => [x, dosis]));
    let unidad = $('tpUnidad').value;
    if (unidad === 'otro') {
      const otro = $('tpOtro').value.trim();
      if (!otro) { msg.textContent = 'Escribe cuál es el tipo de dosis (ej: gotas).'; return; }
      unidad = 'otro: ' + otro;
    }
    const cuerpo = { nombre: $('tpNombre').value.trim(), unidadPastilla: unidad, patologia: $('tpPatologia').value.trim(),
      horas: HORAS_SUGERIDAS[Number($('tpVeces').value)], periodicidad: 'semanal', horarioSemanal };
    const dur = $('tpDias').value;
    if (!dur) { msg.textContent = 'Elige la duración del tratamiento.'; return; }
    const n = dur === 'permanente' ? 0 : Number(dur === 'otro' ? $('tpDiasOtro').value : dur);
    if (dur === 'otro' && !(Number.isInteger(n) && n >= 1 && n <= 365)) { msg.textContent = 'Escribe un número de días entre 1 y 365.'; return; }
    if (n > 0) { const fin = new Date(); fin.setDate(fin.getDate() + n - 1); cuerpo.fechaFin = fin.toLocaleDateString('en-CA'); }
    const res = await apiFetch(`/pacientes/${pacienteActual.id}/tratamientos/`, { method: 'POST', body: JSON.stringify(cuerpo) });
    const d = await leerJSON(res);
    if (!res.ok) { msg.textContent = textoError(d, 'No se pudo guardar.'); return; }
    await verPaciente(pacienteActual.id); $('mensajeTrat').textContent = 'Tratamiento indicado. El paciente ya lo ve en su pastillero.';
  } else if (e.target.id === 'formCita') {
    e.preventDefault();
    const msg = $('mensajeCita'); msg.textContent = '';
    const cuerpo = { paciente: pacienteActual.id, fechaHora: new Date($('citaFecha').value).toISOString(), motivo: $('citaMotivo').value.trim() };
    if (!$('citaFecha').value) { msg.textContent = 'Indica la fecha y la hora.'; return; }
    const res = await apiFetch('/citas/', { method: 'POST', body: JSON.stringify(cuerpo) });
    const d = await leerJSON(res);
    if (!res.ok) { msg.textContent = textoError(d, 'No se pudo agendar.'); return; }
    await verPaciente(pacienteActual.id); $('mensajeCita').textContent = 'Cita agendada.'; cargarAgenda();
  }
});

async function cargarAgenda() {
  const caja = $('listaAgenda');
  const res = await apiFetch('/citas/'); const d = await leerJSON(res);
  if (!res.ok) { caja.innerHTML = `<p class="msg">${seguro(textoError(d, 'No se pudo cargar la agenda.'))}</p>`; return; }
  const porDia = {};
  (d.citas || []).forEach(c => { const k = new Date(c.fechaHora).toLocaleDateString('es-CL', { weekday: 'long', day: 'numeric', month: 'long' }); (porDia[k] = porDia[k] || []).push(c); });
  const base = new Date(d.desde + 'T12:00:00');
  const dias = [0, 1, 2].map(i => { const f = new Date(base); f.setDate(f.getDate() + i); return f.toLocaleDateString('es-CL', { weekday: 'long', day: 'numeric', month: 'long' }); });
  caja.innerHTML = dias.map((k, i) => `<div class="caja"><h3>${i === 0 ? 'Hoy · ' : i === 1 ? 'Mañana · ' : ''}${seguro(k)}</h3>
    <ul class="lista">${(porDia[k] || []).map(c => `<li><strong>${seguro(new Date(c.fechaHora).toLocaleTimeString('es-CL', { hour: '2-digit', minute: '2-digit' }))}</strong> · ${seguro(c.pacienteNombre)}<br><strong>Motivo:</strong> ${seguro(c.motivo)}
      <button class="btn btn-claro" data-paciente="${c.paciente}" type="button" style="margin-top:6px">Ver ficha</button></li>`).join('') || '<li class="suave">Sin citas.</li>'}</ul></div>`).join('');
}
$('btnActualizarAgenda').addEventListener('click', cargarAgenda);
$('btnCerrarPaciente').addEventListener('click', () => $('dlgPaciente').close());
$('listaAgenda').addEventListener('click', e => { const id = e.target.dataset?.paciente; if (id) verPaciente(id); });

// ------------------------------------------------------------------ Arranque
if (token && rol) entrar(); else mostrarVista('auth');
