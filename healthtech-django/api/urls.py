from django.urls import path
from rest_framework.routers import SimpleRouter

from . import profesional, views

router = SimpleRouter()
router.register('medicamentos', views.MedicamentoViewSet, basename='medicamento')
router.register('tomas', views.RegistroTomaViewSet, basename='registrotoma')
router.register('panico', views.PanicoViewSet, basename='panico')

urlpatterns = [
    path('', views.ApiRootView.as_view(), name='api-root'),
    path('auth/registro/', views.RegistroView.as_view(), name='auth-registro'),
    path('auth/login/', views.LoginView.as_view(), name='auth-login'),
    path('auth/refresh/', views.RefrescarTokenView.as_view(), name='auth-refresh'),
    path('auth/logout/', views.LogoutView.as_view(), name='auth-logout'),
    path('auth/perfil/', views.PerfilView.as_view(), name='auth-perfil'),
    path('ficha/', views.FichaCriticaView.as_view(), name='ficha'),
    path('pacientes/', profesional.PacientesView.as_view(), name='pacientes'),
    path('pacientes/<int:pk>/', profesional.PacienteDetalleView.as_view(), name='paciente-detalle'),
    path('pacientes/<int:pk>/tratamientos/', profesional.PacienteTratamientoView.as_view(), name='paciente-tratamientos'),
    path('pacientes/<int:pk>/tratamientos/<int:mid>/', profesional.PacienteHorarioView.as_view(), name='paciente-horario'),
    path('citas/', profesional.CitasView.as_view(), name='citas'),
] + router.urls
