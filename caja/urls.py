from django.urls import path

from . import acceso, finanzas, gestion, inventario, views


urlpatterns = [
    path('ingresar/', acceso.ingresar, name='ingresar'),
    path('salir/', acceso.salir, name='salir'),
    path('clave/', acceso.cambiar_clave, name='cambiar_clave'),
    path('sesion/', acceso.pulso_sesion, name='pulso_sesion'),
    path('', views.caja, name='caja'),
    path('cobrar/', views.cobrar, name='cobrar'),
    path('clientes/buscar/', views.buscar_cliente, name='buscar_cliente'),
    path('productos/', views.productos, name='productos'),
    path('productos/<int:pk>/', views.editar_producto, name='editar_producto'),
    path('productos/<int:pk>/foto/', views.foto_producto, name='foto_producto'),
    path('inventario/', inventario.inventario, name='inventario'),
    path('inventario/<int:pk>/', inventario.actualizar_insumo, name='actualizar_insumo'),
    path('ventas/', views.historial, name='historial'),
    path('finanzas/', finanzas.finanzas, name='finanzas'),
    path('ajustes/', views.ajustes, name='ajustes'),
    path('ajustes/respaldo-anterior/', views.descargar_respaldo_anterior, name='respaldo_anterior'),
    path('gestion/', gestion.gestion, name='gestion'),
    path('gestion/comprobantes/<int:pk>/xml/', gestion.xml_demo, name='xml_demo'),
    path('ride/<uuid:token>/', views.ride, name='ride'),
    path('ride/<uuid:token>/imprimir/', views.imprimir, name='imprimir'),
]
