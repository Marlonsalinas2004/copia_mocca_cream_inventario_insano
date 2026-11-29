from django.urls import path

from . import finanzas, gestion, inventario, views


urlpatterns = [
    path('', views.caja, name='caja'),
    path('cobrar/', views.cobrar, name='cobrar'),
    path('borradores/', views.guardar_borrador, name='guardar_borrador'),
    path('productos/', views.productos, name='productos'),
    path('productos/<int:pk>/', views.editar_producto, name='editar_producto'),
    path('inventario/', inventario.inventario, name='inventario'),
    path('inventario/<int:pk>/', inventario.actualizar_insumo, name='actualizar_insumo'),
    path('ventas/', views.historial, name='historial'),
    path('finanzas/', finanzas.finanzas, name='finanzas'),
    path('ajustes/', views.ajustes, name='ajustes'),
    path('gestion/', gestion.gestion, name='gestion'),
    path('gestion/comprobantes/<int:pk>/xml/', gestion.xml_demo, name='xml_demo'),
    path('ride/<uuid:token>/', views.ride, name='ride'),
    path('ride/<uuid:token>/imprimir/', views.imprimir, name='imprimir'),
]
