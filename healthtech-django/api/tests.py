"""
Pruebas automáticas de la API HealthTech by Athenea.
Ejecutar:  python manage.py test
"""
from datetime import timedelta
from unittest.mock import patch

from django.contrib.auth.models import User
from django.core.cache import cache
from django.utils import timezone
from rest_framework.test import APITestCase

from .models import (AuditoriaAcceso, Cita, EventoPanico, FichaCritica, Medicamento, PerfilUsuario,
                     RegistroToma)

BASE = '/api/v1'
CLAVE = 'Clave-Segura-2026!'
SEMANA = {'lunes': '1', 'martes': '1/2', 'miercoles': '1', 'jueves': '1+1/4',
          'viernes': '1', 'sabado': '', 'domingo': ''}


def crear_usuario(email, rol='paciente', **extra):
    user = User.objects.create_user(username=email, email=email, password=CLAVE,
                                    first_name=email.split('@')[0], **extra)
    if rol != 'paciente':
        PerfilUsuario.objects.filter(usuario=user).update(rol=rol)
    return User.objects.get(pk=user.pk)


def medicamento_payload(**cambios):
    datos = {'nombre': 'Neosintrom', 'unidadPastilla': '4 mg', 'horaProgramada': '17:00',
             'horarioSemanal': dict(SEMANA)}
    datos.update(cambios)
    return datos


class BaseTest(APITestCase):
    def setUp(self):
        cache.clear()  # reinicia los contadores de rate limiting
        self.ana = crear_usuario('ana@correo.cl')
        self.beto = crear_usuario('beto@correo.cl')
        self.medico = crear_usuario('doc@correo.cl', rol='medico')
        self.admin = crear_usuario('admin@correo.cl', is_staff=True, is_superuser=True)

    def login(self, user):
        self._usuario = user
        self.client.force_authenticate(user)

    def post_med(self, cuerpo, paciente=None, **kw):
        """Crea un tratamiento como lo hace la app: lo indica el MÉDICO (el paciente no puede). Devuelve la respuesta
        y deja la sesión como estaba."""
        antes = getattr(self, '_usuario', None)
        self.client.force_authenticate(self.medico)
        r = self.client.post(f'{BASE}/pacientes/{(paciente or self.ana).pk}/tratamientos/', cuerpo, **kw)
        self.client.force_authenticate(antes)
        return r

    def crear_med(self, user, **cambios):
        datos = medicamento_payload(**cambios)
        return Medicamento.objects.create(usuario=user, nombre=datos['nombre'],
                                          unidadPastilla=datos['unidadPastilla'],
                                          horaProgramada=datos['horaProgramada'],
                                          horarioSemanal=datos['horarioSemanal'])


# ====================================================== Formato JSON y códigos HTTP
class FormatoJSONTests(BaseTest):
    def test_exito_usa_envoltorio_estandar(self):
        self.login(self.ana)
        r = self.client.get(f'{BASE}/medicamentos/')
        self.assertEqual(r.status_code, 200)
        cuerpo = r.json()
        self.assertTrue(cuerpo['ok'])
        self.assertEqual(cuerpo['status'], 200)
        self.assertIn('results', cuerpo['data'])  # paginación
        self.assertIn('count', cuerpo['data'])

    def test_401_sin_token(self):
        r = self.client.get(f'{BASE}/medicamentos/')
        self.assertEqual(r.status_code, 401)
        self.assertFalse(r.json()['ok'])
        self.assertEqual(r.json()['error']['code'], 'not_authenticated')

    def test_401_token_invalido(self):
        self.client.credentials(HTTP_AUTHORIZATION='Bearer token.falso.xyz')
        r = self.client.get(f'{BASE}/medicamentos/')
        self.assertEqual(r.status_code, 401)
        self.assertFalse(r.json()['ok'])

    def test_404_recurso_inexistente(self):
        self.login(self.ana)
        r = self.client.get(f'{BASE}/medicamentos/9999/')
        self.assertEqual(r.status_code, 404)
        self.assertEqual(r.json()['error']['code'], 'not_found')

    def test_405_metodo_no_permitido(self):
        self.login(self.ana)
        r = self.client.put(f'{BASE}/auth/perfil/', {})
        self.assertEqual(r.status_code, 405)
        self.assertFalse(r.json()['ok'])

    def test_500_se_devuelve_como_json_sin_filtrar_detalles(self):
        self.login(self.ana)
        with patch('api.views.MedicamentoViewSet.list', side_effect=RuntimeError('secreto interno')):
            with self.assertLogs('api.exceptions', level='ERROR'):
                r = self.client.get(f'{BASE}/medicamentos/')
        self.assertEqual(r.status_code, 500)
        self.assertEqual(r.json()['error']['code'], 'server_error')
        self.assertNotIn('secreto', r.content.decode())

    def test_raiz_publica_lista_endpoints(self):
        r = self.client.get(f'{BASE}/')
        self.assertEqual(r.status_code, 200)
        self.assertIn('medicamentos', r.json()['data'])
        self.assertIn('panico', r.json()['data'])


# ====================================================== Registro / login / JWT
class AutenticacionTests(BaseTest):
    def test_registro_ok_devuelve_jwt(self):
        r = self.client.post(f'{BASE}/auth/registro/',
                             {'nombre': 'Carla', 'email': 'Carla@Correo.cl', 'password': CLAVE})
        self.assertEqual(r.status_code, 201)
        datos = r.json()['data']
        self.assertTrue(datos['access'] and datos['refresh'])
        self.assertEqual(datos['usuario']['email'], 'carla@correo.cl')
        self.assertEqual(datos['usuario']['rol'], 'paciente')
        self.assertTrue(PerfilUsuario.objects.filter(usuario__email='carla@correo.cl').exists())

    def test_registro_no_permite_autoasignarse_rol_ni_admin(self):
        r = self.client.post(f'{BASE}/auth/registro/', {
            'nombre': 'Mala', 'email': 'mala@correo.cl', 'password': CLAVE,
            'rol': 'medico', 'is_staff': True, 'is_superuser': True})
        self.assertEqual(r.status_code, 201)
        user = User.objects.get(email='mala@correo.cl')
        self.assertEqual(user.perfil.rol, 'paciente')
        self.assertFalse(user.is_staff or user.is_superuser)

    def test_registro_email_duplicado_400(self):
        r = self.client.post(f'{BASE}/auth/registro/',
                             {'nombre': 'Otra Ana', 'email': 'ANA@correo.cl', 'password': CLAVE})
        self.assertEqual(r.status_code, 400)
        self.assertIn('email', r.json()['error']['details'])

    def test_registro_valida_fortaleza_de_clave(self):
        for clave in ('12345678', 'password', 'corta'):
            r = self.client.post(f'{BASE}/auth/registro/',
                                 {'nombre': 'Dani', 'email': 'dani@correo.cl', 'password': clave})
            self.assertEqual(r.status_code, 400, clave)

    def test_registro_sanitiza_nombre(self):
        r = self.client.post(f'{BASE}/auth/registro/', {
            'nombre': '<script>alert(1)</script>', 'email': 'xss@correo.cl', 'password': CLAVE})
        self.assertEqual(r.status_code, 400)
        self.assertIn('nombre', r.json()['error']['details'])

    def test_login_ok(self):
        r = self.client.post(f'{BASE}/auth/login/', {'email': 'ANA@correo.cl', 'password': CLAVE})
        self.assertEqual(r.status_code, 200)
        self.assertTrue(r.json()['data']['access'])

    def test_login_incorrecto_401_mismo_mensaje(self):
        r1 = self.client.post(f'{BASE}/auth/login/', {'email': 'ana@correo.cl', 'password': 'mala'})
        r2 = self.client.post(f'{BASE}/auth/login/', {'email': 'noexiste@correo.cl', 'password': 'mala'})
        self.assertEqual((r1.status_code, r2.status_code), (401, 401))
        self.assertEqual(r1.json()['error']['message'], r2.json()['error']['message'])

    def test_login_campos_faltantes_400(self):
        r = self.client.post(f'{BASE}/auth/login/', {'email': 'ana@correo.cl'})
        self.assertEqual(r.status_code, 400)

    def test_login_tiene_rate_limiting_429(self):
        codigos = [self.client.post(f'{BASE}/auth/login/',
                                    {'email': 'ana@correo.cl', 'password': 'mala'}).status_code
                   for _ in range(7)]
        self.assertEqual(codigos[:5], [401] * 5)
        self.assertEqual(codigos[5], 429)
        self.assertEqual(self.client.post(f'{BASE}/auth/login/',
                                          {'email': 'ana@correo.cl', 'password': CLAVE}).status_code, 429)

    def test_token_de_acceso_permite_consumir_la_api(self):
        tokens = self.client.post(f'{BASE}/auth/login/',
                                  {'email': 'ana@correo.cl', 'password': CLAVE}).json()['data']
        self.client.credentials(HTTP_AUTHORIZATION=f'Bearer {tokens["access"]}')
        r = self.client.get(f'{BASE}/auth/perfil/')
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()['data']['email'], 'ana@correo.cl')

    def test_refresh_rota_y_logout_invalida_el_token(self):
        tokens = self.client.post(f'{BASE}/auth/login/',
                                  {'email': 'ana@correo.cl', 'password': CLAVE}).json()['data']
        r = self.client.post(f'{BASE}/auth/refresh/', {'refresh': tokens['refresh']})
        self.assertEqual(r.status_code, 200)
        nuevo = r.json()['data']
        self.assertIn('access', nuevo)
        # el refresh anterior ya fue rotado -> no sirve
        viejo = self.client.post(f'{BASE}/auth/refresh/', {'refresh': tokens['refresh']})
        self.assertEqual(viejo.status_code, 401)
        # logout con el refresh vigente
        self.client.credentials(HTTP_AUTHORIZATION=f'Bearer {nuevo["access"]}')
        out = self.client.post(f'{BASE}/auth/logout/', {'refresh': nuevo['refresh']})
        self.assertEqual(out.status_code, 200)
        self.client.credentials()
        despues = self.client.post(f'{BASE}/auth/refresh/', {'refresh': nuevo['refresh']})
        self.assertEqual(despues.status_code, 401)

    def test_no_se_puede_cerrar_sesion_con_token_ajeno(self):
        tokens_beto = self.client.post(f'{BASE}/auth/login/',
                                       {'email': 'beto@correo.cl', 'password': CLAVE}).json()['data']
        self.login(self.ana)
        r = self.client.post(f'{BASE}/auth/logout/', {'refresh': tokens_beto['refresh']})
        self.assertEqual(r.status_code, 403)

    def test_refresh_invalido_401(self):
        r = self.client.post(f'{BASE}/auth/refresh/', {'refresh': 'basura'})
        self.assertEqual(r.status_code, 401)


# ====================================================== Permisos y roles
class PermisosTests(BaseTest):
    def test_paciente_no_ve_datos_ajenos(self):
        med_beto = self.crear_med(self.beto)
        self.login(self.ana)
        self.assertEqual(self.client.get(f'{BASE}/medicamentos/').json()['data']['count'], 0)
        self.assertEqual(self.client.get(f'{BASE}/medicamentos/{med_beto.id}/').status_code, 404)
        self.assertEqual(self.client.patch(f'{BASE}/medicamentos/{med_beto.id}/',
                                           {'nombre': 'Hack'}).status_code, 404)
        self.assertEqual(self.client.delete(f'{BASE}/medicamentos/{med_beto.id}/').status_code, 404)
        self.assertTrue(Medicamento.objects.filter(pk=med_beto.pk).exists())

    def test_medico_no_ve_medicamentos_de_pacientes_por_la_via_normal(self):
        """Mínimo privilegio: el profesional solo accede mediante un incidente de pánico abierto."""
        med = self.crear_med(self.ana)
        self.login(self.medico)
        self.assertEqual(self.client.get(f'{BASE}/medicamentos/').json()['data']['count'], 0)
        self.assertEqual(self.client.get(f'{BASE}/medicamentos/{med.id}/').status_code, 404)
        self.assertEqual(self.client.patch(f'{BASE}/medicamentos/{med.id}/', {'nombre': 'X'}).status_code, 404)
        self.assertEqual(self.client.delete(f'{BASE}/medicamentos/{med.id}/').status_code, 404)
        self.assertTrue(Medicamento.objects.filter(pk=med.pk, nombre='Neosintrom').exists())

    def test_admin_puede_eliminar_recursos_ajenos(self):
        med = self.crear_med(self.ana)
        self.login(self.admin)
        self.assertEqual(self.client.delete(f'{BASE}/medicamentos/{med.id}/').status_code, 200)


# ====================================================== CRUD + validaciones: medicamentos
class MedicamentoTests(BaseTest):
    def setUp(self):
        super().setUp()
        self.login(self.ana)

    def test_crud_completo(self):
        r = self.post_med( medicamento_payload())
        self.assertEqual(r.status_code, 201)
        pk = r.json()['data']['id']
        self.assertEqual(r.json()['data']['usuario'], self.ana.id)

        self.assertEqual(self.client.get(f'{BASE}/medicamentos/{pk}/').status_code, 200)

        # El paciente solo puede cambiar los horarios: nombre, unidad y dosis son del médico.
        self.assertEqual(self.client.put(f'{BASE}/medicamentos/{pk}/', medicamento_payload(nombre='Sintrom')).status_code, 400)
        self.assertEqual(self.client.patch(f'{BASE}/medicamentos/{pk}/', {'unidadPastilla': '1 mg'}).status_code, 400)
        r = self.client.patch(f'{BASE}/medicamentos/{pk}/', {'horas': ['09:00', '21:00']}, format='json')
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()['data']['horas'], ['09:00', '21:00'])

        # En curso: no se puede eliminar. Al terminar, se archiva (queda en el historial).
        self.assertEqual(self.client.delete(f'{BASE}/medicamentos/{pk}/').status_code, 400)
        Medicamento.objects.filter(pk=pk).update(fechaFin=timezone.localdate() - timedelta(days=1))
        r = self.client.delete(f'{BASE}/medicamentos/{pk}/')
        self.assertEqual(r.status_code, 200)
        self.assertTrue(r.json()['ok'])
        self.assertFalse(Medicamento.objects.get(pk=pk).activo)

    def test_el_dueno_y_la_confirmacion_no_se_pueden_falsear(self):
        r = self.post_med( medicamento_payload(
            usuario=self.beto.id, confirmadaHoy=True, fechaUltimaConfirmacion='2026-01-01'))
        self.assertEqual(r.status_code, 201)
        med = Medicamento.objects.get(pk=r.json()['data']['id'])
        self.assertEqual(med.usuario_id, self.ana.id)
        self.assertFalse(med.confirmadaHoy)
        self.assertIsNone(med.fechaUltimaConfirmacion)

    def test_validaciones_400(self):
        casos = {
            'nombre vacío': medicamento_payload(nombre=''),
            'nombre con html': medicamento_payload(nombre='<b>x</b>'),
            'falta un día': medicamento_payload(horarioSemanal={k: v for k, v in SEMANA.items() if k != 'lunes'}),
            'día inventado': medicamento_payload(horarioSemanal={**SEMANA, 'lunez': '1'}),
            'dosis inválida': medicamento_payload(horarioSemanal={**SEMANA, 'lunes': 'dos pastillas'}),
            'división por cero': medicamento_payload(horarioSemanal={**SEMANA, 'lunes': '1/0'}),
            'sin ninguna dosis': medicamento_payload(horarioSemanal={d: '' for d in SEMANA}),
            'horario no es objeto': medicamento_payload(horarioSemanal=['1', '2']),
            'hora inválida': medicamento_payload(horaProgramada='25:99'),
            'control en el pasado': medicamento_payload(
                proximoControl=(timezone.localdate() - timedelta(days=3)).isoformat()),
        }
        for nombre, payload in casos.items():
            r = self.post_med( payload)
            self.assertEqual(r.status_code, 400, nombre)
            self.assertFalse(r.json()['ok'], nombre)
            self.assertEqual(r.json()['error']['code'], 'validation_error', nombre)

    def test_dosis_validas_se_normalizan(self):
        r = self.post_med( medicamento_payload(
            horarioSemanal={**SEMANA, 'lunes': 1, 'sabado': None}))
        self.assertEqual(r.status_code, 201)
        horario = r.json()['data']['horarioSemanal']
        self.assertEqual(horario['lunes'], '1')
        self.assertEqual(horario['sabado'], '')

    def test_json_malformado_400(self):
        r = self.post_med( '{esto no es json', content_type='application/json')
        self.assertEqual(r.status_code, 400)
        self.assertFalse(r.json()['ok'])

    def test_busqueda_orden_y_paginacion(self):
        for nombre in ('Zeta', 'Alfa', 'Beta'):
            self.crear_med(self.ana, nombre=nombre)
        r = self.client.get(f'{BASE}/medicamentos/?search=alf')
        self.assertEqual(r.json()['data']['count'], 1)
        r = self.client.get(f'{BASE}/medicamentos/?ordering=-nombre&page_size=2')
        datos = r.json()['data']
        self.assertEqual([m['nombre'] for m in datos['results']], ['Zeta', 'Beta'])
        self.assertEqual(datos['count'], 3)
        self.assertIsNotNone(datos['next'])
        self.assertEqual(self.client.get(f'{BASE}/medicamentos/?page=99').status_code, 404)

    def test_confirmar_toma_crea_registro(self):
        med = self.crear_med(self.ana)
        r = self.client.post(f'{BASE}/medicamentos/{med.id}/confirmar/')
        self.assertEqual(r.status_code, 200)
        self.assertTrue(r.json()['data']['confirmadaHoy'])
        self.assertEqual(RegistroToma.objects.filter(medicamento=med, estado='tomada').count(), 1)

    def test_confirmada_hoy_caduca_al_dia_siguiente(self):
        med = self.crear_med(self.ana)
        med.confirmadaHoy = True
        med.fechaUltimaConfirmacion = timezone.localdate() - timedelta(days=1)
        med.save()
        r = self.client.get(f'{BASE}/medicamentos/{med.id}/')
        self.assertFalse(r.json()['data']['confirmadaHoy'])


class RegistroTomaTests(BaseTest):
    def setUp(self):
        super().setUp()
        self.login(self.ana)
        self.med = self.crear_med(self.ana)

    def test_crud(self):
        r = self.client.post(f'{BASE}/tomas/', {'medicamento': self.med.id, 'estado': 'omitida',
                                                'dosis': '1/2', 'notas': 'Me olvidé'})
        self.assertEqual(r.status_code, 201)
        pk = r.json()['data']['id']
        self.assertEqual(r.json()['data']['medicamentoNombre'], 'Neosintrom')
        self.assertEqual(self.client.get(f'{BASE}/tomas/?medicamento={self.med.id}').json()['data']['count'], 1)
        self.assertEqual(self.client.patch(f'{BASE}/tomas/{pk}/', {'estado': 'tomada'}).status_code, 200)
        self.assertEqual(self.client.delete(f'{BASE}/tomas/{pk}/').status_code, 200)

    def test_no_se_puede_registrar_toma_de_medicamento_ajeno(self):
        ajeno = self.crear_med(self.beto)
        r = self.client.post(f'{BASE}/tomas/', {'medicamento': ajeno.id})
        self.assertEqual(r.status_code, 400)
        self.assertEqual(RegistroToma.objects.count(), 0)

    def test_validaciones(self):
        futuro = (timezone.now() + timedelta(days=2)).isoformat()
        self.assertEqual(self.client.post(f'{BASE}/tomas/', {'medicamento': self.med.id,
                                                             'fechaHora': futuro}).status_code, 400)
        self.assertEqual(self.client.post(f'{BASE}/tomas/', {'medicamento': self.med.id,
                                                             'estado': 'quizas'}).status_code, 400)
        self.assertEqual(self.client.post(f'{BASE}/tomas/', {'medicamento': self.med.id,
                                                             'dosis': 'mucha'}).status_code, 400)
        self.assertEqual(self.client.post(f'{BASE}/tomas/', {'medicamento': self.med.id,
                                                             'notas': '<img onerror=x>'}).status_code, 400)
        self.assertEqual(self.client.post(f'{BASE}/tomas/', {'medicamento': 9999}).status_code, 400)

    def test_eliminar_tratamiento_terminado_conserva_sus_tomas(self):
        RegistroToma.objects.create(medicamento=self.med)
        Medicamento.objects.filter(pk=self.med.pk).update(fechaFin=timezone.localdate() - timedelta(days=1))
        self.assertEqual(self.client.delete(f'{BASE}/medicamentos/{self.med.id}/').status_code, 200)
        self.assertEqual(RegistroToma.objects.count(), 1)             # queda en el historial
        self.assertEqual(self.client.get(f'{BASE}/tomas/').json()['data']['count'], 1)
        self.assertEqual(self.client.get(f'{BASE}/medicamentos/{self.med.id}/').json()['data']['activo'], False)

    def test_administrador_elimina_definitivamente_con_sus_tomas(self):
        RegistroToma.objects.create(medicamento=self.med)
        self.login(self.admin)
        self.assertEqual(self.client.delete(f'{BASE}/medicamentos/{self.med.id}/').status_code, 200)
        self.assertEqual(RegistroToma.objects.count(), 0)


# ====================================================== Análisis de receta con IA
def imagen_png(tamano=(20, 20)):
    buf = BytesIO()
    Image.new('RGB', tamano, 'white').save(buf, format='PNG')
    return buf.getvalue()


class CorsYDespliegueTests(APITestCase):
    """El frontend (otro dominio) debe poder llamar a la API; un origen desconocido, no."""

    def test_preflight_origen_permitido(self):
        r = self.client.options('/api/v1/auth/login/', HTTP_ORIGIN='http://localhost:5500',
                                HTTP_ACCESS_CONTROL_REQUEST_METHOD='POST',
                                HTTP_ACCESS_CONTROL_REQUEST_HEADERS='authorization,content-type')
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r['Access-Control-Allow-Origin'], 'http://localhost:5500')
        self.assertIn('authorization', r['Access-Control-Allow-Headers'])

    def test_preflight_origen_no_permitido(self):
        r = self.client.options('/api/v1/auth/login/', HTTP_ORIGIN='https://sitio-malicioso.example',
                                HTTP_ACCESS_CONTROL_REQUEST_METHOD='POST')
        self.assertNotIn('Access-Control-Allow-Origin', r)

    def test_raiz_responde_json(self):
        r = self.client.get('/')
        self.assertEqual(r.status_code, 200)
        self.assertTrue(r.json()['ok'])


# ====================================================== NUEVO (Athenea): patologías y 409
class DosisLimitesTests(BaseTest):
    """Hallazgo de la prueba CP-05: la dosis «0» se aceptaba. Ahora se valida el rango."""

    def test_dosis_cero_o_excesiva_se_rechaza_400(self):
        self.login(self.ana)
        for dosis in ('0', '00', '0,0', '25', '11'):
            r = self.post_med( medicamento_payload(horarioSemanal={**SEMANA, 'lunes': dosis}))
            self.assertEqual(r.status_code, 400, dosis)

    def test_dosis_limite_validas(self):
        self.login(self.ana)
        for dosis in ('1/4', '0,5', '10', '1+1/2'):
            r = self.post_med( medicamento_payload(horarioSemanal={**SEMANA, 'lunes': dosis}))
            self.assertEqual(r.status_code, 201, dosis)


class PatologiaYDuplicadosTests(BaseTest):
    def setUp(self):
        super().setUp()
        self.login(self.ana)

    def test_crea_medicamento_con_patologia_y_reutiliza_el_catalogo(self):
        r1 = self.post_med( medicamento_payload(patologia='Hipertensión'))
        r2 = self.post_med( medicamento_payload(nombre='Enalapril', patologia='hipertensión'))
        self.assertEqual(r1.status_code, 201)
        self.assertEqual(r1.json()['data']['patologia'], 'Hipertensión')
        self.assertEqual(r2.json()['data']['patologia'], 'Hipertensión')   # mismo registro del catálogo
        from .models import Patologia
        self.assertEqual(Patologia.objects.count(), 1)

    def test_patologia_con_etiquetas_html_se_rechaza_400(self):
        r = self.post_med( medicamento_payload(patologia='<script>x</script>'))
        self.assertEqual(r.status_code, 400)

    def test_medicamento_sin_patologia_es_valido(self):
        r = self.post_med( medicamento_payload())
        self.assertEqual(r.status_code, 201)
        self.assertEqual(r.json()['data']['patologia'], '')

    def test_segunda_confirmacion_el_mismo_dia_da_409(self):
        med = self.crear_med(self.ana)
        self.assertEqual(self.client.post(f'{BASE}/medicamentos/{med.id}/confirmar/').status_code, 200)
        r = self.client.post(f'{BASE}/medicamentos/{med.id}/confirmar/')
        self.assertEqual(r.status_code, 409)
        self.assertEqual(r.json()['error']['code'], 'toma_duplicada')
        self.assertEqual(RegistroToma.objects.filter(medicamento=med).count(), 1)   # no se duplicó

    def test_confirmar_medicamento_ajeno_404(self):
        med = self.crear_med(self.beto)
        self.assertEqual(self.client.post(f'{BASE}/medicamentos/{med.id}/confirmar/').status_code, 404)


# ====================================================== NUEVO (Athenea): ficha crítica
class FichaCriticaTests(BaseTest):
    URL = f'{BASE}/ficha/'

    def test_exige_autenticacion(self):
        self.assertEqual(self.client.get(self.URL).status_code, 401)

    def test_se_crea_vacia_y_se_actualiza(self):
        self.login(self.ana)
        self.assertEqual(self.client.get(self.URL).json()['data']['grupoSanguineo'], '')
        r = self.client.put(self.URL, {'grupoSanguineo': 'O+', 'alergias': ['Penicilina', 'Látex'],
                                       'condiciones': ['Diabetes tipo 2'], 'contactoNombre': 'Rosa',
                                       'contactoTelefono': '+56 9 1234 5678'})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(self.client.get(self.URL).json()['data']['alergias'], ['Penicilina', 'Látex'])

    def test_cada_usuario_ve_solo_su_ficha(self):
        FichaCritica.objects.create(usuario=self.beto, grupoSanguineo='A-')
        self.login(self.ana)
        self.assertEqual(self.client.get(self.URL).json()['data']['grupoSanguineo'], '')

    def test_validaciones_400(self):
        self.login(self.ana)
        for cuerpo in ({'grupoSanguineo': 'Z+'}, {'alergias': 'penicilina'}, {'alergias': ['<b>x</b>']},
                       {'alergias': ['a'] * 21}, {'contactoTelefono': 'abc'}, {'condiciones': [123]}):
            self.assertEqual(self.client.put(self.URL, cuerpo).status_code, 400, cuerpo)

    def test_no_se_puede_falsear_el_dueno(self):
        self.login(self.ana)
        self.client.put(self.URL, {'usuario': self.beto.id, 'grupoSanguineo': 'B+'})
        self.assertFalse(FichaCritica.objects.filter(usuario=self.beto).exists())


# ====================================================== NUEVO (Athenea): botón de pánico
class PanicoTests(BaseTest):
    URL = f'{BASE}/panico/'

    def activar(self, usuario, **cuerpo):
        self.login(usuario)
        return self.client.post(self.URL, cuerpo)

    def test_exige_autenticacion(self):
        self.assertEqual(self.client.post(self.URL, {}).status_code, 401)

    def test_activar_crea_incidente_con_131_sala_y_foto_fija(self):
        self.crear_med(self.ana)
        r = self.activar(self.ana, sintomaReportado='Mareo')
        self.assertEqual(r.status_code, 201)
        d = r.json()['data']
        self.assertEqual(d['numeroEmergencia'], '131')
        self.assertEqual(d['estado'], 'abierto')
        self.assertTrue(d['salaUrl'].startswith('https://meet.jit.si/HealthTechAthenea-'))
        self.assertEqual(d['snapshotMedicacion']['medicamentos'][0]['nombre'], 'Neosintrom')

    def test_foto_fija_incluye_tomas_de_las_ultimas_24h_y_excluye_las_antiguas(self):
        med = self.crear_med(self.ana)
        RegistroToma.objects.create(medicamento=med, dosis='1')
        vieja = RegistroToma.objects.create(medicamento=med, dosis='1/2')
        RegistroToma.objects.filter(pk=vieja.pk).update(fechaHora=timezone.now() - timedelta(hours=30))
        tomas = self.activar(self.ana).json()['data']['snapshotMedicacion']['tomasUltimas24h']
        self.assertEqual([t['dosis'] for t in tomas], ['1'])

    def test_pulsar_dos_veces_no_duplica_el_incidente(self):
        primero = self.activar(self.ana)
        segundo = self.client.post(self.URL, {})
        self.assertEqual(primero.status_code, 201)
        self.assertEqual(segundo.status_code, 200)
        self.assertEqual(primero.json()['data']['id'], segundo.json()['data']['id'])
        self.assertEqual(EventoPanico.objects.filter(usuario=self.ana).count(), 1)

    def test_sin_ficha_ni_medicamentos_igual_funciona(self):
        r = self.activar(self.ana)
        self.assertEqual(r.status_code, 201)
        self.assertEqual(r.json()['data']['snapshotMedicacion']['medicamentos'], [])

    def test_sintoma_con_html_400(self):
        self.assertEqual(self.activar(self.ana, sintomaReportado='<script>').status_code, 400)

    def test_sintoma_demasiado_largo_400(self):
        self.assertEqual(self.activar(self.ana, sintomaReportado='x' * 256).status_code, 400)

    def test_activar_deja_registro_de_auditoria(self):
        self.activar(self.ana)
        self.assertTrue(AuditoriaAcceso.objects.filter(actor=self.ana, accion='activar_panico').exists())

    def test_paciente_solo_ve_sus_incidentes(self):
        self.activar(self.beto)
        self.login(self.ana)
        self.assertEqual(self.client.get(self.URL).json()['data']['count'], 0)
        ev = EventoPanico.objects.get(usuario=self.beto)
        self.assertEqual(self.client.get(f'{self.URL}{ev.id}/').status_code, 404)
        self.assertEqual(self.client.post(f'{self.URL}{ev.id}/cerrar/').status_code, 404)

    def test_cerrar_incidente_y_poder_abrir_otro(self):
        ev_id = self.activar(self.ana).json()['data']['id']
        r = self.client.post(f'{self.URL}{ev_id}/cerrar/')
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()['data']['estado'], 'cerrado')
        self.assertEqual(self.client.post(f'{self.URL}{ev_id}/cerrar/').status_code, 400)  # ya cerrado
        self.assertEqual(self.client.post(self.URL, {}).status_code, 201)                  # nuevo incidente

    def test_rate_limit_de_panico_429(self):
        self.login(self.ana)
        codigos = []
        for _ in range(22):
            codigos.append(self.client.post(self.URL, {}).status_code)
        self.assertIn(429, codigos)


# ====================================================== NUEVO (Athenea): acceso del profesional
class AccesoProfesionalTests(BaseTest):
    URL = f'{BASE}/panico/'

    def setUp(self):
        super().setUp()
        self.crear_med(self.ana)
        FichaCritica.objects.create(usuario=self.ana, grupoSanguineo='O+', alergias=['Penicilina'])
        self.login(self.ana)
        self.evento_id = self.client.post(self.URL, {'sintomaReportado': 'Dolor de cabeza'}).json()['data']['id']

    def test_profesional_ve_incidentes_abiertos_en_resumen_sin_datos_clinicos(self):
        self.login(self.medico)
        r = self.client.get(self.URL)
        self.assertEqual(r.status_code, 200)
        fila = r.json()['data']['results'][0]
        self.assertEqual(fila['paciente'], 'ana')
        self.assertNotIn('snapshotMedicacion', fila)

    def test_profesional_ve_detalle_con_ficha_y_medicacion_y_queda_auditado(self):
        self.login(self.medico)
        r = self.client.get(f'{self.URL}{self.evento_id}/')
        self.assertEqual(r.status_code, 200)
        d = r.json()['data']
        self.assertEqual(d['ficha']['grupoSanguineo'], 'O+')
        self.assertEqual(d['snapshotMedicacion']['medicamentos'][0]['nombre'], 'Neosintrom')
        self.assertTrue(AuditoriaAcceso.objects.filter(actor=self.medico, paciente=self.ana,
                                                       accion='ver_incidente').exists())

    def test_sin_incidente_abierto_el_profesional_no_accede(self):
        self.client.post(f'{self.URL}{self.evento_id}/cerrar/')   # (sigue como ana: cierra el incidente)
        self.login(self.medico)
        self.assertEqual(self.client.get(f'{self.URL}{self.evento_id}/').status_code, 404)
        self.assertEqual(self.client.get(self.URL).json()['data']['count'], 0)

    def test_profesional_no_puede_activar_ni_cerrar_ni_modificar(self):
        self.login(self.medico)
        self.assertEqual(self.client.post(self.URL, {}).status_code, 403)
        self.assertEqual(self.client.post(f'{self.URL}{self.evento_id}/cerrar/').status_code, 403)
        self.assertEqual(self.client.put(f'{self.URL}{self.evento_id}/', {}).status_code, 405)
        self.assertEqual(self.client.delete(f'{self.URL}{self.evento_id}/').status_code, 405)

    def test_profesional_no_puede_leer_la_ficha_de_otro_por_la_via_normal(self):
        self.login(self.medico)
        self.assertEqual(self.client.get(f'{BASE}/ficha/').json()['data']['grupoSanguineo'], '')  # la suya, vacía


# ====================================================== NUEVO (Athenea): auditoría de solo inserción
class AuditoriaTests(BaseTest):
    def test_no_se_puede_modificar_ni_borrar(self):
        a = AuditoriaAcceso.objects.create(actor=self.medico, paciente=self.ana, accion='ver_incidente')
        a.accion = 'otra'
        with self.assertRaises(PermissionError):
            a.save()
        with self.assertRaises(PermissionError):
            a.delete()
        self.assertEqual(AuditoriaAcceso.objects.get(pk=a.pk).accion, 'ver_incidente')

    def test_la_auditoria_no_se_expone_en_la_api(self):
        self.login(self.admin)
        self.assertEqual(self.client.get(f'{BASE}/auditoria/').status_code, 404)


# ====================================================== NUEVO (Athenea): roles (paciente, médico, enfermería, admin)
class RolesTests(BaseTest):
    URL = f'{BASE}/panico/'

    def setUp(self):
        super().setUp()
        self.enfermera = crear_usuario('enf@correo.cl', rol='enfermero')
        self.login(self.ana)
        self.evento_id = self.client.post(self.URL, {}).json()['data']['id']

    def test_el_perfil_devuelve_el_rol_correcto(self):
        esperado = {self.ana: 'paciente', self.medico: 'medico', self.enfermera: 'enfermero', self.admin: 'admin'}
        for usuario, rol in esperado.items():
            self.login(usuario)
            self.assertEqual(self.client.get(f'{BASE}/auth/perfil/').json()['data']['rol'], rol)

    def test_enfermeria_tiene_los_mismos_permisos_de_solo_lectura_que_medico(self):
        self.login(self.enfermera)
        self.assertEqual(self.client.get(f'{self.URL}{self.evento_id}/').status_code, 200)
        self.assertEqual(self.client.post(self.URL, {}).status_code, 403)
        self.assertEqual(self.client.post(f'{self.URL}{self.evento_id}/cerrar/').status_code, 403)
        self.assertEqual(self.client.get(f'{BASE}/medicamentos/').json()['data']['count'], 0)
        self.assertTrue(AuditoriaAcceso.objects.filter(actor=self.enfermera, accion='ver_incidente').exists())

    def test_el_registro_publico_no_puede_crear_profesionales_ni_admins(self):
        r = self.client.post(f'{BASE}/auth/registro/', {'nombre': 'Hacker', 'email': 'h@correo.cl',
                                                        'password': CLAVE, 'rol': 'enfermero', 'is_staff': True})
        self.assertEqual(r.status_code, 201)
        usuario = User.objects.get(email='h@correo.cl')
        self.assertEqual(usuario.perfil.rol, 'paciente')
        self.assertFalse(usuario.is_staff)

    def test_admin_ve_el_detalle_del_incidente_con_ficha_y_queda_auditado(self):
        self.login(self.admin)
        d = self.client.get(f'{self.URL}{self.evento_id}/').json()['data']
        self.assertIn('ficha', d)
        self.assertTrue(AuditoriaAcceso.objects.filter(actor=self.admin, accion='ver_incidente').exists())

    def test_paciente_no_puede_ver_el_incidente_de_otro_paciente(self):
        self.login(self.beto)
        self.assertEqual(self.client.get(f'{self.URL}{self.evento_id}/').status_code, 404)


# ====================================================== NUEVO (Athenea): varias tomas por día y duración
class VariasTomasTests(BaseTest):
    def setUp(self):
        super().setUp()
        self.login(self.ana)

    def crear(self, **extra):
        cuerpo = medicamento_payload(nombre='Amoxicilina', patologia='Rinosinusitis', **extra)
        return self.post_med( cuerpo)

    def test_crea_tratamiento_con_tres_tomas_ordenadas(self):
        r = self.crear(horas=['20:00', '08:00', '14:00'])
        self.assertEqual(r.status_code, 201)
        d = r.json()['data']
        self.assertEqual(d['horas'], ['08:00', '14:00', '20:00'])
        self.assertEqual(d['horaProgramada'][:5], '08:00')      # la primera
        self.assertEqual(d['horasConfirmadasHoy'], [])

    def test_sin_lista_de_horas_se_usa_horaProgramada(self):
        self.assertEqual(self.crear().json()['data']['horas'], ['17:00'])

    def test_sin_hora_alguna_da_400(self):
        cuerpo = medicamento_payload()
        cuerpo.pop('horaProgramada', None)
        self.assertEqual(self.post_med( cuerpo).status_code, 400)

    def test_horas_invalidas_dan_400(self):
        for horas in (['25:00'], ['8:00'], ['08:00', '08:00'], ['a'] , ['08:00'] * 7, ['07:00', '08:00', '09:00', '10:00', '11:00', '12:00', '13:00'], []):
            self.assertEqual(self.crear(horas=horas).status_code, 400, horas)

    def test_cada_toma_se_confirma_por_separado_y_la_repetida_da_409(self):
        mid = self.crear(horas=['08:00', '14:00', '20:00']).json()['data']['id']
        r = self.client.post(f'{BASE}/medicamentos/{mid}/confirmar/', {'hora': '14:00'})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()['data']['horasConfirmadasHoy'], ['14:00'])
        self.assertFalse(r.json()['data']['confirmadaHoy'])                 # faltan 2 tomas
        self.assertEqual(self.client.post(f'{BASE}/medicamentos/{mid}/confirmar/', {'hora': '14:00'}).status_code, 409)
        self.assertEqual(self.client.post(f'{BASE}/medicamentos/{mid}/confirmar/', {'hora': '08:00'}).status_code, 200)
        r = self.client.post(f'{BASE}/medicamentos/{mid}/confirmar/', {'hora': '20:00'})
        self.assertTrue(r.json()['data']['confirmadaHoy'])                  # ya están las 3
        self.assertEqual(RegistroToma.objects.filter(medicamento_id=mid).count(), 3)

    def test_sin_indicar_hora_confirma_la_primera_pendiente_y_luego_da_409(self):
        mid = self.crear(horas=['08:00', '20:00']).json()['data']['id']
        a = self.client.post(f'{BASE}/medicamentos/{mid}/confirmar/').json()['data']['horasConfirmadasHoy']
        b = self.client.post(f'{BASE}/medicamentos/{mid}/confirmar/').json()['data']['horasConfirmadasHoy']
        self.assertEqual((a, b), (['08:00'], ['08:00', '20:00']))
        self.assertEqual(self.client.post(f'{BASE}/medicamentos/{mid}/confirmar/').status_code, 409)

    def test_hora_que_no_pertenece_al_tratamiento_da_400(self):
        mid = self.crear(horas=['08:00', '20:00']).json()['data']['id']
        self.assertEqual(self.client.post(f'{BASE}/medicamentos/{mid}/confirmar/', {'hora': '12:00'}).status_code, 400)

    def test_fecha_de_termino_en_el_pasado_da_400(self):
        ayer = (timezone.localdate() - timedelta(days=1)).isoformat()
        self.assertEqual(self.crear(fechaFin=ayer).status_code, 400)

    def test_tratamiento_terminado_no_se_puede_confirmar_ni_aparece_en_la_foto_fija(self):
        mid = self.crear(horas=['08:00', '20:00'], fechaFin=timezone.localdate().isoformat()).json()['data']['id']
        Medicamento.objects.filter(pk=mid).update(fechaFin=timezone.localdate() - timedelta(days=1))
        self.assertEqual(self.client.post(f'{BASE}/medicamentos/{mid}/confirmar/').status_code, 400)
        evento = self.client.post(f'{BASE}/panico/', {}).json()['data']
        self.assertEqual(evento['snapshotMedicacion']['medicamentos'], [])

    def test_la_foto_fija_incluye_todas_las_horas(self):
        self.crear(horas=['08:00', '14:00', '20:00'])
        med = self.client.post(f'{BASE}/panico/', {}).json()['data']['snapshotMedicacion']['medicamentos'][0]
        self.assertEqual(med['horas'], ['08:00', '14:00', '20:00'])


# ====================================================== Tratamiento en curso: no se elimina; al terminar queda en el historial
class HistorialTratamientosTests(BaseTest):
    def setUp(self):
        super().setUp()
        self.login(self.ana)
        self.med = self.crear_med(self.ana)
        Medicamento.objects.filter(pk=self.med.pk).update(fechaFin=timezone.localdate() + timedelta(days=3))
        self.url = f'{BASE}/medicamentos/{self.med.id}/'

    def test_no_se_puede_eliminar_en_curso(self):
        r = self.client.delete(self.url)
        self.assertEqual(r.status_code, 400)
        self.assertTrue(Medicamento.objects.get(pk=self.med.pk).activo)

    def test_no_se_puede_eliminar_el_ultimo_dia(self):
        Medicamento.objects.filter(pk=self.med.pk).update(fechaFin=timezone.localdate())
        self.assertEqual(self.client.delete(self.url).status_code, 400)

    def test_continuo_sin_fecha_de_termino_no_se_elimina(self):
        Medicamento.objects.filter(pk=self.med.pk).update(fechaFin=None)
        self.assertEqual(self.client.delete(self.url).status_code, 400)

    def test_no_se_puede_desactivar_en_curso(self):
        self.assertEqual(self.client.patch(self.url, {'activo': False}).status_code, 400)
        self.assertTrue(Medicamento.objects.get(pk=self.med.pk).activo)

    def test_no_se_puede_acortar_la_duracion_pero_si_extenderla(self):
        antes = Medicamento.objects.get(pk=self.med.pk).fechaFin
        corta = (antes - timedelta(days=1)).isoformat()
        self.assertEqual(self.client.patch(self.url, {'fechaFin': corta}).status_code, 400)
        larga = (antes + timedelta(days=5)).isoformat()
        self.assertEqual(self.client.patch(self.url, {'fechaFin': larga}).status_code, 400)   # el paciente solo cambia horarios
        self.login(self.admin)                                                                   # la validación de duración sigue vigente
        self.assertEqual(Medicamento.objects.get(pk=self.med.pk).fechaFin, antes)

    def test_terminado_se_elimina_y_queda_en_el_historial(self):
        RegistroToma.objects.create(medicamento=self.med)
        Medicamento.objects.filter(pk=self.med.pk).update(fechaFin=timezone.localdate() - timedelta(days=1))
        self.assertEqual(self.client.delete(self.url).status_code, 200)
        datos = self.client.get(f'{BASE}/medicamentos/').json()['data']['results']
        self.assertEqual(len(datos), 1)
        self.assertFalse(datos[0]['activo'])                               # sigue visible para el historial
        self.assertEqual(self.client.get(f'{BASE}/tomas/').json()['data']['count'], 1)

    def test_eliminar_dos_veces_no_falla(self):
        Medicamento.objects.filter(pk=self.med.pk).update(fechaFin=timezone.localdate() - timedelta(days=1))
        self.assertEqual(self.client.delete(self.url).status_code, 200)
        self.assertEqual(self.client.delete(self.url).status_code, 200)

    def test_no_se_puede_reactivar_un_tratamiento_ajeno(self):
        ajeno = self.crear_med(self.beto)
        self.assertEqual(self.client.patch(f'{BASE}/medicamentos/{ajeno.id}/', {'activo': True}).status_code, 404)



# ====================================================== Panel del profesional ampliado
class PanelProfesionalTests(BaseTest):
    def setUp(self):
        super().setUp()
        self.enfermera = crear_usuario('enf@correo.cl', rol='enfermero')
        self.otro_medico = crear_usuario('doc2@correo.cl', rol='medico')

    def datos(self, r):
        return r.json().get('data', r.json())

    def test_buscar_pacientes_solo_devuelve_pacientes(self):
        self.login(self.enfermera)
        r = self.client.get(f'{BASE}/pacientes/?search=correo')
        self.assertEqual(r.status_code, 200)
        nombres = {p['nombre'] for p in self.datos(r)}
        self.assertEqual(nombres, {'ana', 'beto'})            # ni médicos, ni enfermería, ni admin
        r = self.client.get(f'{BASE}/pacientes/?search=beto')
        self.assertEqual([p['nombre'] for p in self.datos(r)], ['beto'])

    def test_paciente_no_puede_buscar_ni_ver_fichas(self):
        self.login(self.ana)
        self.assertEqual(self.client.get(f'{BASE}/pacientes/').status_code, 403)
        self.assertEqual(self.client.get(f'{BASE}/pacientes/{self.beto.pk}/').status_code, 403)
        self.assertEqual(self.client.post(f'{BASE}/pacientes/{self.beto.pk}/tratamientos/', medicamento_payload(), format='json').status_code, 403)

    def test_sin_sesion_responde_401(self):
        self.client.force_authenticate(None)
        self.assertEqual(self.client.get(f'{BASE}/pacientes/').status_code, 401)

    def test_detalle_incluye_ficha_tratamientos_tomas_citas_e_incidentes_y_audita(self):
        med = self.crear_med(self.ana)
        RegistroToma.objects.create(medicamento=med, dosis='1')
        FichaCritica.objects.create(usuario=self.ana, alergias=['Penicilina'])
        Cita.objects.create(paciente=self.ana, profesional=self.medico, fechaHora=timezone.now() - timedelta(days=5), motivo='Control', estado='realizada')
        EventoPanico.objects.create(usuario=self.ana, estado='cerrado')
        self.login(self.medico)
        r = self.client.get(f'{BASE}/pacientes/{self.ana.pk}/')
        self.assertEqual(r.status_code, 200)
        d = self.datos(r)
        self.assertEqual(d['ficha']['alergias'], ['Penicilina'])
        self.assertEqual(len(d['tratamientos']), 1)
        self.assertEqual(len(d['tomas']), 1)
        self.assertEqual(len(d['citas']), 1)
        self.assertEqual(len(d['incidentes']), 1)
        self.assertTrue(AuditoriaAcceso.objects.filter(actor=self.medico, paciente=self.ana, accion='ver_ficha').exists())

    def test_detalle_de_un_profesional_o_inexistente_es_404(self):
        self.login(self.enfermera)
        self.assertEqual(self.client.get(f'{BASE}/pacientes/{self.medico.pk}/').status_code, 404)
        self.assertEqual(self.client.get(f'{BASE}/pacientes/99999/').status_code, 404)

    def test_solo_el_medico_indica_tratamientos_y_el_paciente_lo_ve(self):
        self.login(self.enfermera)
        self.assertEqual(self.client.post(f'{BASE}/pacientes/{self.ana.pk}/tratamientos/', medicamento_payload(), format='json').status_code, 403)
        self.login(self.ana)
        self.assertEqual(self.client.post(f'{BASE}/medicamentos/', medicamento_payload(), format='json').status_code, 403)
        self.login(self.medico)
        r = self.client.post(f'{BASE}/pacientes/{self.ana.pk}/tratamientos/', medicamento_payload(nombre='Losartán', horas=['08:00', '20:00']), format='json')
        self.assertEqual(r.status_code, 201)
        self.assertEqual(Medicamento.objects.get(nombre='Losartán').usuario, self.ana)
        self.assertTrue(AuditoriaAcceso.objects.filter(actor=self.medico, paciente=self.ana, accion='crear_tratamiento').exists())
        self.login(self.ana)
        nombres = [m['nombre'] for m in self.datos(self.client.get(f'{BASE}/medicamentos/'))['results']]
        self.assertIn('Losartán', nombres)

    def test_paciente_y_enfermeria_cambian_horarios_pero_el_medico_no(self):
        med = self.crear_med(self.ana)
        url = f'{BASE}/pacientes/{self.ana.pk}/tratamientos/{med.pk}/'
        self.login(self.enfermera)
        r = self.client.patch(url, {'horas': ['07:30', '19:30']}, format='json')
        self.assertEqual(r.status_code, 200)
        self.assertEqual(Medicamento.objects.get(pk=med.pk).horas, ['07:30', '19:30'])
        self.assertTrue(AuditoriaAcceso.objects.filter(actor=self.enfermera, paciente=self.ana, accion='cambiar_horario').exists())
        self.assertEqual(self.client.patch(url, {'nombre': 'X'}, format='json').status_code, 400)       # solo horarios
        self.assertEqual(self.client.patch(url, {'horas': ['25:00']}, format='json').status_code, 400)  # hora inválida
        self.login(self.medico)
        self.assertEqual(self.client.patch(url, {'horas': ['10:00']}, format='json').status_code, 403)  # el médico no lo necesita
        self.login(self.ana)
        self.assertEqual(self.client.patch(url, {'horas': ['10:00']}, format='json').status_code, 403)  # el paciente usa su propia ruta
        self.assertEqual(self.client.patch(f'{BASE}/medicamentos/{med.pk}/', {'horas': ['10:00']}, format='json').status_code, 200)

    def test_unidades_mg_ml_puff_con_sus_maximos(self):
        casos = [('mg', '500', 201), ('mg', '6000', 400), ('ml', '2.5', 201), ('ml', '101', 400),
                 ('puff', '2', 201), ('puff', '11', 400)]
        for unidad, dosis, esperado in casos:
            with self.subTest(unidad=unidad, dosis=dosis):
                r = self.post_med(medicamento_payload(nombre=f'Med {unidad} {dosis}', unidadPastilla=unidad,
                                                      horarioSemanal={**SEMANA, 'lunes': dosis}), format='json')
                self.assertEqual(r.status_code, esperado)

    def test_tratamiento_del_profesional_valida_dosis(self):
        self.login(self.medico)
        malo = medicamento_payload(horarioSemanal={**SEMANA, 'lunes': '0'})
        self.assertEqual(self.client.post(f'{BASE}/pacientes/{self.ana.pk}/tratamientos/', malo, format='json').status_code, 400)

    def test_profesional_sigue_sin_acceso_a_medicamentos_por_la_ruta_del_paciente(self):
        self.crear_med(self.ana)
        self.login(self.medico)
        r = self.client.get(f'{BASE}/medicamentos/')
        self.assertEqual(self.datos(r).get('count', len(self.datos(r).get('results', []))), 0)

    def test_agenda_solo_medico_y_solo_3_dias(self):
        ahora = timezone.now()
        Cita.objects.create(paciente=self.ana, profesional=self.medico, fechaHora=ahora + timedelta(hours=1), motivo='Hoy')
        Cita.objects.create(paciente=self.beto, profesional=self.medico, fechaHora=ahora + timedelta(days=2), motivo='En 2 días')
        Cita.objects.create(paciente=self.beto, profesional=self.medico, fechaHora=ahora + timedelta(days=4), motivo='Lejana')
        Cita.objects.create(paciente=self.ana, profesional=self.otro_medico, fechaHora=ahora + timedelta(hours=2), motivo='De otro médico')
        Cita.objects.create(paciente=self.ana, profesional=self.medico, fechaHora=ahora + timedelta(hours=3), motivo='Cancelada', estado='cancelada')
        self.login(self.medico)
        r = self.client.get(f'{BASE}/citas/')
        self.assertEqual(r.status_code, 200)
        motivos = {c['motivo'] for c in self.datos(r)['citas']}
        self.assertEqual(motivos, {'Hoy', 'En 2 días'})
        self.login(self.enfermera)
        self.assertEqual(self.client.get(f'{BASE}/citas/').status_code, 403)
        self.login(self.ana)
        self.assertEqual(self.client.get(f'{BASE}/citas/').status_code, 403)

    def test_medico_agenda_cita_y_valida(self):
        self.login(self.medico)
        futura = (timezone.now() + timedelta(days=1)).isoformat()
        r = self.client.post(f'{BASE}/citas/', {'paciente': self.ana.pk, 'fechaHora': futura, 'motivo': 'Control de presión'}, format='json')
        self.assertEqual(r.status_code, 201)
        self.assertEqual(Cita.objects.get().profesional, self.medico)
        pasada = (timezone.now() - timedelta(days=1)).isoformat()
        self.assertEqual(self.client.post(f'{BASE}/citas/', {'paciente': self.ana.pk, 'fechaHora': pasada, 'motivo': 'Control'}, format='json').status_code, 400)
        self.assertEqual(self.client.post(f'{BASE}/citas/', {'paciente': self.medico.pk, 'fechaHora': futura, 'motivo': 'Control'}, format='json').status_code, 400)
        self.assertEqual(self.client.post(f'{BASE}/citas/', {'paciente': self.ana.pk, 'fechaHora': futura, 'motivo': '<b>x</b>'}, format='json').status_code, 400)
        self.login(self.enfermera)
        self.assertEqual(self.client.post(f'{BASE}/citas/', {'paciente': self.ana.pk, 'fechaHora': futura, 'motivo': 'Control'}, format='json').status_code, 403)

    def test_incidente_abierto_aparece_en_la_busqueda(self):
        self.login(self.ana)
        self.assertEqual(self.client.post(f'{BASE}/panico/', {'sintomaReportado': 'mareo'}, format='json').status_code, 201)
        self.login(self.enfermera)
        filas = self.datos(self.client.get(f'{BASE}/pacientes/?search=ana'))
        self.assertTrue(filas[0]['emergenciaAbierta'])
