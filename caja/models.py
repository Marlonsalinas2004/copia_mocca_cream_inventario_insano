from django.db import models
from django.utils import timezone


class MetodoPago(models.TextChoices):
    EFECTIVO = 'efectivo', 'Efectivo'
    TARJETA = 'tarjeta', 'Tarjeta de crédito'
    DEBITO = 'debito', 'Tarjeta de débito'
    TRANSFERENCIA = 'transferencia', 'Transferencia'


class TipoProducto(models.TextChoices):
    REGULAR = 'regular', 'Producto para venta'
    PERSONALIZABLE = 'personalizable', 'Helado personalizable'
    TOPPING = 'topping', 'Topping'


class UnidadInsumo(models.TextChoices):
    UNIDAD = 'u', 'Unidades (u)'
    GRAMO = 'g', 'Gramos (g)'
    MILILITRO = 'ml', 'Mililitros (ml)'


class TipoMovimiento(models.TextChoices):
    APERTURA = 'apertura', 'Stock inicial'
    ENTRADA = 'entrada', 'Reposición'
    AJUSTE = 'ajuste', 'Ajuste por conteo'
    VENTA = 'venta', 'Consumo por venta'
    COMPRA = 'compra', 'Compra'
    ANULACION = 'anulacion', 'Devolución por anulación'
    MERMA = 'merma', 'Merma'


class Producto(models.Model):
    nombre = models.CharField(max_length=80)
    categoria = models.CharField(max_length=40)
    subcategoria = models.CharField(max_length=40, blank=True)
    precio_centavos = models.PositiveIntegerField()
    activo = models.BooleanField(default=True)
    visible_en_menu = models.BooleanField(default=True)
    tipo = models.CharField(max_length=16, choices=TipoProducto.choices, default=TipoProducto.REGULAR)
    empresa = models.ForeignKey('Empresa', null=True, on_delete=models.PROTECT)
    familia = models.ForeignKey('Categoria', null=True, on_delete=models.PROTECT)
    tarifa = models.ForeignKey('TarifaIVA', null=True, blank=True, on_delete=models.PROTECT)
    codigo = models.CharField(max_length=25, blank=True)
    control_inventario = models.CharField(max_length=10, choices=[('receta', 'Por receta'), ('unidad', 'Por unidad')], default='receta')

    class Meta:
        constraints = [models.UniqueConstraint(fields=['empresa', 'codigo'], condition=~models.Q(codigo=''), name='codigo_producto_empresa')]

    def __str__(self):
        return self.nombre


class FotoProducto(models.Model):
    producto = models.OneToOneField(Producto, primary_key=True, on_delete=models.CASCADE, related_name='foto')
    contenido = models.BinaryField()


class TipoInsumo(models.TextChoices):
    INGREDIENTE = 'Ingrediente', 'Ingrediente'
    EMPAQUE = 'Empaque', 'Empaque o desechable'
    PORCION = 'Porción preparada', 'Porción preparada (postres y similares)'


class Insumo(models.Model):
    empresa = models.ForeignKey('Empresa', null=True, on_delete=models.PROTECT)
    nombre = models.CharField(max_length=80)
    unidad = models.CharField(max_length=10)
    medida = models.ForeignKey('UnidadMedida', null=True, on_delete=models.PROTECT)
    existencia = models.DecimalField(max_digits=12, decimal_places=3, default=0)
    minimo = models.DecimalField(max_digits=12, decimal_places=3, default=0)
    costo_unitario = models.DecimalField(max_digits=12, decimal_places=4, default=0)
    tipo = models.CharField(max_length=40, choices=TipoInsumo.choices, default=TipoInsumo.INGREDIENTE)
    activo = models.BooleanField(default=True)
    # Cómo se compra o se produce: «Galón» con 3785 ml, «Funda 1 kg» con 1000 g, «Torta entera» con 12 porciones.
    presentacion = models.CharField(max_length=40, blank=True, verbose_name='presentación de compra')
    contenido_presentacion = models.DecimalField(max_digits=12, decimal_places=3, default=0,
                                                 verbose_name='cantidad por presentación')

    class Meta:
        constraints = [models.UniqueConstraint(fields=['empresa', 'nombre'], name='nombre_insumo_empresa')]

    def __str__(self):
        return self.nombre


class IngredienteProducto(models.Model):
    producto = models.ForeignKey(Producto, related_name='receta', on_delete=models.CASCADE)
    insumo = models.ForeignKey(Insumo, on_delete=models.PROTECT)
    cantidad = models.DecimalField(max_digits=12, decimal_places=3)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['producto', 'insumo'], name='ingrediente_por_producto')]


class Venta(models.Model):
    class Estado(models.TextChoices):
        BORRADOR = 'borrador', 'Borrador'
        EMITIDA = 'emitida', 'Emitida'
        ANULADA = 'anulada', 'Anulada'

    class Preparacion(models.TextChoices):
        PENDIENTE = 'pendiente', 'Pendiente'
        PREPARANDO = 'preparando', 'Preparando'
        ENTREGADO = 'entregado', 'Entregado'

    token = models.UUIDField(unique=True)
    fecha = models.DateTimeField(auto_now_add=True)
    metodo_pago = models.CharField(max_length=16, choices=MetodoPago.choices)
    total_centavos = models.PositiveIntegerField()
    recibido_centavos = models.PositiveIntegerField(null=True, blank=True)
    empresa = models.ForeignKey('Empresa', null=True, on_delete=models.PROTECT)
    punto = models.ForeignKey('PuntoEmision', null=True, on_delete=models.PROTECT)
    sesion = models.ForeignKey('SesionCaja', null=True, blank=True, on_delete=models.PROTECT)
    operador = models.ForeignKey('Operador', null=True, on_delete=models.PROTECT)
    cliente = models.ForeignKey('Cliente', null=True, on_delete=models.PROTECT)
    comprador = models.JSONField(default=dict, blank=True)
    subtotal_0 = models.PositiveIntegerField(default=0)
    subtotal_iva = models.PositiveIntegerField(default=0)
    descuento = models.PositiveIntegerField(default=0)
    iva = models.PositiveIntegerField(default=0)
    propina = models.PositiveIntegerField(default=0)
    cambio_registrado = models.PositiveIntegerField(null=True, blank=True)
    estado = models.CharField(max_length=12, choices=Estado.choices, default=Estado.EMITIDA)
    preparacion = models.CharField(max_length=12, choices=Preparacion.choices, default=Preparacion.PENDIENTE)
    pedido_borrador = models.JSONField(default=list, blank=True)

    @property
    def cambio_centavos(self):
        if self.cambio_registrado is not None:
            return self.cambio_registrado
        if self.recibido_centavos is not None:
            return self.recibido_centavos - self.total_centavos
        return None


class Detalle(models.Model):
    venta = models.ForeignKey(Venta, related_name='detalles', on_delete=models.CASCADE)
    producto = models.ForeignKey(Producto, on_delete=models.PROTECT)
    nombre = models.CharField(max_length=80)
    cantidad = models.PositiveSmallIntegerField()
    precio_centavos = models.PositiveIntegerField()
    toppings = models.JSONField(default=list, blank=True)
    variante = models.ForeignKey('Variante', null=True, on_delete=models.PROTECT)
    tarifa = models.ForeignKey('TarifaIVA', null=True, blank=True, on_delete=models.PROTECT)
    codigo = models.CharField(max_length=25, blank=True)
    descuento = models.PositiveIntegerField(default=0)
    base_imponible = models.PositiveIntegerField(default=0)
    valor_iva = models.PositiveIntegerField(default=0)

    @property
    def importe_centavos(self):
        precio_toppings = sum(topping['precio'] for topping in self.toppings)
        return self.cantidad * (self.precio_centavos + precio_toppings)


class MovimientoInventario(models.Model):
    insumo = models.ForeignKey(Insumo, on_delete=models.PROTECT)
    venta = models.ForeignKey(Venta, null=True, blank=True, on_delete=models.PROTECT)
    tipo = models.CharField(max_length=10, choices=TipoMovimiento.choices)
    cantidad = models.DecimalField(max_digits=12, decimal_places=3)
    saldo = models.DecimalField(max_digits=12, decimal_places=3)
    fecha = models.DateTimeField(auto_now_add=True)
    local = models.ForeignKey('Local', null=True, on_delete=models.PROTECT)
    operador = models.ForeignKey('Operador', null=True, on_delete=models.PROTECT)
    detalle = models.ForeignKey(Detalle, null=True, blank=True, on_delete=models.PROTECT)
    detalle_compra = models.ForeignKey('DetalleCompra', null=True, blank=True, on_delete=models.PROTECT)
    costo_unitario = models.DecimalField(max_digits=12, decimal_places=4, default=0)


AVISO_PRIVACIDAD = ('Aviso de privacidad: usamos tu identificación, nombre y datos de contacto para registrar tu compra, '
                    'entregar tu comprobante interno y atender solicitudes relacionadas con la compra. Puedes pedir en el '
                    'local acceso, corrección o eliminación de tus datos.')


class Factura(models.Model):
    venta = models.OneToOneField(Venta, related_name='factura', on_delete=models.PROTECT)
    estado_sri = models.CharField(max_length=20, default='interno')
    negocio = models.CharField(max_length=80, default='MoccaCream')
    terminal = models.CharField(max_length=40, default='Caja principal')
    # Copia del aviso vigente al cobrar, como el nombre del negocio: el comprobante no cambia si luego se edita el aviso.
    aviso_privacidad = models.TextField(blank=True)


class Impresion(models.Model):
    factura = models.ForeignKey(Factura, related_name='impresiones', on_delete=models.CASCADE)
    fecha = models.DateTimeField(auto_now_add=True)
    estado = models.CharField(max_length=20, default='solicitada')


class Configuracion(models.Model):
    negocio = models.CharField(max_length=80, default='MoccaCream')
    terminal = models.CharField(max_length=40, default='Caja principal')
    pago_predeterminado = models.CharField(max_length=16, default=MetodoPago.EFECTIVO)
    impresion_automatica = models.BooleanField(default=False)
    exigir_receta = models.BooleanField(default=True, verbose_name='vender solo productos con receta e inventario')
    aviso_privacidad = models.TextField(max_length=600, default=AVISO_PRIVACIDAD, blank=True,
                                        verbose_name='aviso de privacidad del comprobante')
    descuento_maximo = models.PositiveSmallIntegerField(
        default=10, verbose_name='descuento sin autorización (%)',
        help_text='Un descuento mayor a este porcentaje requiere la autorización de Administración.')


class Empresa(models.Model):
    ruc = models.CharField(max_length=13, unique=True, null=True, blank=True)
    razon_social = models.CharField(max_length=200)
    nombre_comercial = models.CharField(max_length=100, blank=True)
    direccion_matriz = models.CharField(max_length=300, blank=True)
    obligado_contabilidad = models.BooleanField(default=False)
    regimen = models.CharField(max_length=30, default='General')
    contribuyente_especial = models.CharField(max_length=20, blank=True)
    agente_retencion = models.CharField(max_length=20, blank=True)
    ambiente = models.PositiveSmallIntegerField(choices=[(1, 'Demostración')], default=1)

    def __str__(self):
        return self.nombre_comercial or self.razon_social


class Local(models.Model):
    empresa = models.ForeignKey(Empresa, on_delete=models.PROTECT)
    codigo = models.CharField(max_length=3)
    nombre = models.CharField(max_length=50)
    direccion = models.CharField(max_length=300, blank=True)
    activo = models.BooleanField(default=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['empresa', 'codigo'], name='codigo_local_empresa')]

    def __str__(self):
        return f'{self.codigo} · {self.nombre}'


class PuntoEmision(models.Model):
    local = models.ForeignKey(Local, on_delete=models.PROTECT)
    codigo = models.CharField(max_length=3)
    descripcion = models.CharField(max_length=100)
    secuencial_factura = models.PositiveIntegerField(default=0, editable=False)
    secuencial_nota_credito = models.PositiveIntegerField(default=0, editable=False)
    activo = models.BooleanField(default=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['local', 'codigo'], name='codigo_punto_local')]

    def __str__(self):
        return f'{self.local.codigo}-{self.codigo} · {self.descripcion}'


class Operador(models.Model):
    class Rol(models.TextChoices):
        ADMIN = 'admin', 'Administración'
        CAJA = 'caja', 'Caja'

    empresa = models.ForeignKey(Empresa, on_delete=models.PROTECT)
    local = models.ForeignKey(Local, null=True, blank=True, on_delete=models.PROTECT)
    usuario = models.CharField(max_length=50, unique=True)
    nombre = models.CharField(max_length=80)
    correo = models.EmailField(blank=True, help_text='Para recuperar la clave desde la pantalla de ingreso.')
    clave_hash = models.CharField(max_length=128, blank=True, editable=False)
    rol = models.CharField(max_length=10, choices=Rol.choices, default=Rol.CAJA)
    activo = models.BooleanField(default=True)
    pin_hash = models.CharField(max_length=128, blank=True, editable=False)
    debe_cambiar_clave = models.BooleanField(default=False, verbose_name='debe cambiar la clave al ingresar')
    intentos_fallidos = models.PositiveSmallIntegerField(default=0, editable=False)
    bloqueado_hasta = models.DateTimeField(null=True, blank=True, editable=False)
    ultimo_acceso = models.DateTimeField(null=True, blank=True, editable=False, verbose_name='último acceso')
    version_sesion = models.PositiveIntegerField(default=1, editable=False)

    class Meta:
        constraints = [
            models.CheckConstraint(condition=models.Q(rol__in=['admin', 'caja']), name='operador_rol_admin_o_caja'),
        ]

    def __str__(self):
        return self.nombre

    @property
    def tiene_credencial(self):
        return bool(self.clave_hash or self.pin_hash)

    def puede_trabajar_en(self, punto):
        return (self.activo and punto.activo and punto.local.activo and punto.local.empresa_id == self.empresa_id
                and (not self.local_id or self.local_id == punto.local_id))


class Categoria(models.Model):
    empresa = models.ForeignKey(Empresa, on_delete=models.PROTECT)
    nombre = models.CharField(max_length=40)
    orden = models.PositiveSmallIntegerField(default=0)
    activo = models.BooleanField(default=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['empresa', 'nombre'], name='categoria_empresa')]

    def __str__(self):
        return self.nombre


class TarifaIVA(models.Model):
    codigo_sri = models.CharField(max_length=10, unique=True)
    porcentaje = models.DecimalField(max_digits=5, decimal_places=2)
    descripcion = models.CharField(max_length=80)

    def __str__(self):
        return f'{self.descripcion} ({self.porcentaje} %)'


class UnidadMedida(models.Model):
    nombre = models.CharField(max_length=40)
    abreviatura = models.CharField(max_length=10, unique=True)

    def __str__(self):
        return f'{self.nombre} ({self.abreviatura})'


class Tamano(models.Model):
    """Tamaño de vaso o envase. Su capacidad y su empaque son editables y se aplican a todas las bebidas de ese tamaño."""
    class Linea(models.TextChoices):
        CALIENTE = 'caliente', 'Bebidas calientes'
        FRIA = 'fria', 'Bebidas frías y nevados'

    empresa = models.ForeignKey(Empresa, on_delete=models.PROTECT)
    linea = models.CharField(max_length=10, choices=Linea.choices)
    nombre = models.CharField(max_length=30)
    capacidad_ml = models.DecimalField(max_digits=8, decimal_places=1, verbose_name='capacidad (ml)')
    onzas = models.DecimalField(max_digits=5, decimal_places=1, default=0, verbose_name='capacidad (oz)')
    orden = models.PositiveSmallIntegerField(default=0)
    medida_confirmada = models.BooleanField(default=False)

    class Meta:
        ordering = ['linea', 'orden', 'pk']
        constraints = [models.UniqueConstraint(fields=['empresa', 'linea', 'nombre'], name='tamano_por_linea')]

    def __str__(self):
        tipo = 'caliente' if self.linea == self.Linea.CALIENTE else 'frío'
        return f'{self.nombre} {tipo} · {self.capacidad_ml:g} ml'


class EmpaqueTamano(models.Model):
    tamano = models.ForeignKey(Tamano, related_name='empaques', on_delete=models.CASCADE)
    insumo = models.ForeignKey(Insumo, on_delete=models.PROTECT)
    cantidad = models.DecimalField(max_digits=12, decimal_places=3)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['tamano', 'insumo'], name='insumo_por_tamano')]


class Variante(models.Model):
    producto = models.ForeignKey(Producto, related_name='variantes', on_delete=models.PROTECT)
    tamano = models.ForeignKey(Tamano, null=True, blank=True, related_name='variantes', on_delete=models.PROTECT)
    # Falso mientras las cantidades de la receta sean estimadas; se marca al medirlas en el local.
    receta_confirmada = models.BooleanField(default=False)
    nombre = models.CharField(max_length=60)
    precio_centavos = models.PositiveIntegerField()
    porcion_base = models.DecimalField(max_digits=12, decimal_places=3, default=0)
    max_sabores = models.PositiveSmallIntegerField(default=0)
    toppings_incluidos = models.PositiveSmallIntegerField(default=0)
    principal = models.BooleanField(default=False)
    activo = models.BooleanField(default=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=['producto', 'nombre'], name='nombre_variante_producto'),
            models.UniqueConstraint(fields=['producto'], condition=models.Q(principal=True), name='principal_por_producto'),
        ]

    def __str__(self):
        return f'{self.producto} · {self.nombre}'


class RecetaVariante(models.Model):
    variante = models.ForeignKey(Variante, related_name='receta', on_delete=models.CASCADE)
    insumo = models.ForeignKey(Insumo, on_delete=models.PROTECT)
    cantidad = models.DecimalField(max_digits=12, decimal_places=3)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['variante', 'insumo'], name='insumo_por_variante')]


class GrupoOpciones(models.Model):
    class Consumo(models.TextChoices):
        FIJO = 'fijo', 'Consumo fijo'
        REPARTO = 'reparto', 'Reparto de la porción base'

    empresa = models.ForeignKey(Empresa, on_delete=models.PROTECT)
    nombre = models.CharField(max_length=80)
    tipo_consumo = models.CharField(max_length=10, choices=Consumo.choices, default=Consumo.FIJO)
    min_seleccion = models.PositiveSmallIntegerField(default=0)
    max_seleccion = models.PositiveSmallIntegerField(default=4)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['empresa', 'nombre'], name='nombre_grupo_empresa')]

    def __str__(self):
        return self.nombre


class ProductoGrupo(models.Model):
    producto = models.ForeignKey(Producto, related_name='grupos_asignados', on_delete=models.CASCADE)
    grupo = models.ForeignKey(GrupoOpciones, on_delete=models.PROTECT)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['producto', 'grupo'], name='grupo_por_producto')]


class Opcion(models.Model):
    grupo = models.ForeignKey(GrupoOpciones, related_name='opciones', on_delete=models.PROTECT)
    insumo = models.ForeignKey(Insumo, null=True, blank=True, on_delete=models.PROTECT)
    producto_extra = models.ForeignKey(Producto, null=True, blank=True, on_delete=models.PROTECT)
    nombre = models.CharField(max_length=80)
    precio_extra = models.PositiveIntegerField(default=0)
    cantidad_consumo = models.DecimalField(max_digits=12, decimal_places=3, default=0)
    activo = models.BooleanField(default=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['grupo', 'producto_extra'], condition=models.Q(producto_extra__isnull=False), name='extra_por_grupo')]

    def __str__(self):
        return self.nombre


class StockLocal(models.Model):
    insumo = models.ForeignKey(Insumo, on_delete=models.PROTECT)
    local = models.ForeignKey(Local, on_delete=models.PROTECT)
    cantidad = models.DecimalField(max_digits=12, decimal_places=3, default=0)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=['insumo', 'local'], name='stock_por_insumo_local'),
            models.CheckConstraint(condition=models.Q(cantidad__gte=0), name='stock_no_negativo'),
        ]


class TipoIdentificacion(models.Model):
    codigo_sri = models.CharField(max_length=2, unique=True)
    nombre = models.CharField(max_length=60)

    def __str__(self):
        return self.nombre


class Cliente(models.Model):
    empresa = models.ForeignKey(Empresa, on_delete=models.PROTECT)
    tipo_identificacion = models.ForeignKey(TipoIdentificacion, on_delete=models.PROTECT)
    identificacion = models.CharField(max_length=20)
    nombre = models.CharField(max_length=200)
    direccion = models.CharField(max_length=300, blank=True)
    correo = models.EmailField(blank=True)
    telefono = models.CharField(max_length=25, blank=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['empresa', 'identificacion'], name='cliente_empresa_identificacion')]

    def __str__(self):
        return self.nombre


class Proveedor(models.Model):
    empresa = models.ForeignKey(Empresa, on_delete=models.PROTECT)
    tipo_identificacion = models.ForeignKey(TipoIdentificacion, on_delete=models.PROTECT)
    identificacion = models.CharField(max_length=20)
    nombre = models.CharField(max_length=200)
    telefono = models.CharField(max_length=25, blank=True)
    correo = models.EmailField(blank=True)
    activo = models.BooleanField(default=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['empresa', 'identificacion'], name='proveedor_empresa_identificacion')]

    def __str__(self):
        return self.nombre


class Compra(models.Model):
    empresa = models.ForeignKey(Empresa, on_delete=models.PROTECT)
    local = models.ForeignKey(Local, on_delete=models.PROTECT)
    proveedor = models.ForeignKey(Proveedor, on_delete=models.PROTECT)
    operador = models.ForeignKey(Operador, on_delete=models.PROTECT)
    numero_factura = models.CharField(max_length=25)
    fecha = models.DateField()
    subtotal = models.PositiveIntegerField()
    iva = models.PositiveIntegerField()
    total = models.PositiveIntegerField()

    class Meta:
        constraints = [models.UniqueConstraint(fields=['proveedor', 'numero_factura'], name='factura_por_proveedor')]


class DetalleCompra(models.Model):
    compra = models.ForeignKey(Compra, related_name='detalles', on_delete=models.PROTECT)
    insumo = models.ForeignKey(Insumo, on_delete=models.PROTECT)
    cantidad = models.DecimalField(max_digits=12, decimal_places=3)
    costo_unitario = models.DecimalField(max_digits=12, decimal_places=4)
    subtotal = models.PositiveIntegerField()


class SesionCaja(models.Model):
    punto = models.ForeignKey(PuntoEmision, on_delete=models.PROTECT)
    operador = models.ForeignKey(Operador, on_delete=models.PROTECT)
    fecha_apertura = models.DateTimeField(auto_now_add=True)
    fecha_operativa = models.DateField(default=timezone.localdate)
    fecha_cierre = models.DateTimeField(null=True, blank=True)
    monto_inicial = models.PositiveIntegerField()
    monto_esperado = models.IntegerField(null=True, blank=True)
    monto_contado = models.PositiveIntegerField(null=True, blank=True)
    diferencia = models.IntegerField(null=True, blank=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['punto'], condition=models.Q(fecha_cierre__isnull=True), name='sesion_abierta_por_punto')]
        indexes = [models.Index(fields=['punto', 'fecha_operativa'], name='sesiones_punto_fecha')]


class CierreDiario(models.Model):
    punto = models.ForeignKey(PuntoEmision, related_name='cierres_diarios', on_delete=models.PROTECT)
    fecha = models.DateField()
    operador = models.ForeignKey(Operador, on_delete=models.PROTECT)
    registrado = models.DateTimeField(auto_now_add=True)
    balance = models.JSONField()

    class Meta:
        constraints = [models.UniqueConstraint(fields=['punto', 'fecha'], name='cierre_diario_por_punto')]


class MovimientoCaja(models.Model):
    sesion = models.ForeignKey(SesionCaja, related_name='movimientos', on_delete=models.PROTECT)
    operador = models.ForeignKey(Operador, on_delete=models.PROTECT)
    venta = models.ForeignKey(Venta, null=True, blank=True, on_delete=models.PROTECT)
    tipo = models.CharField(max_length=15, choices=[('ingreso', 'Ingreso'), ('retiro', 'Retiro'), ('gasto', 'Gasto'), ('venta', 'Venta'), ('devolucion', 'Devolución')])
    monto = models.IntegerField()
    motivo = models.CharField(max_length=200)
    fecha = models.DateTimeField(auto_now_add=True)


class FormaPago(models.Model):
    codigo = models.CharField(max_length=16, unique=True)
    codigo_sri = models.CharField(max_length=2, blank=True)
    nombre = models.CharField(max_length=80)
    activa = models.BooleanField(default=True)

    def __str__(self):
        return self.nombre


class Pago(models.Model):
    venta = models.ForeignKey(Venta, related_name='pagos', on_delete=models.PROTECT)
    forma = models.ForeignKey(FormaPago, on_delete=models.PROTECT)
    valor = models.PositiveIntegerField()
    referencia = models.CharField(max_length=50, blank=True)


class DetalleOpcion(models.Model):
    detalle = models.ForeignKey(Detalle, related_name='opciones_registradas', on_delete=models.PROTECT)
    opcion = models.ForeignKey(Opcion, null=True, on_delete=models.PROTECT)
    nombre = models.CharField(max_length=80)
    precio_extra = models.PositiveIntegerField()
    cantidad_consumida = models.DecimalField(max_digits=12, decimal_places=3, default=0)


PRIMER_SECUENCIAL_CAJA_SRI = 1_000_000


class ComprobanteElectronico(models.Model):
    class Tipo(models.TextChoices):
        FACTURA = '01', 'Factura'
        NOTA = '04', 'Nota de crédito'

    INTERNO = 'interno'
    PENDIENTE = 'pendiente'
    RECIBIDO = 'enviado'
    AUTORIZADO = 'autorizado'
    RECHAZADO = 'rechazado'
    clase_estado = [(INTERNO, 'Registro interno'), ('pendiente', 'Pendiente'), ('enviado', 'Enviado en demo'),
                    ('autorizado', 'Autorizado en demo'), ('rechazado', 'Rechazado en demo')]
    venta = models.ForeignKey(Venta, related_name='comprobantes', on_delete=models.PROTECT)
    punto = models.ForeignKey(PuntoEmision, on_delete=models.PROTECT)
    original = models.ForeignKey('self', null=True, blank=True, on_delete=models.PROTECT)
    tipo = models.CharField(max_length=2, choices=Tipo.choices)
    secuencial = models.PositiveIntegerField()
    fecha_emision = models.DateField()
    clave_acceso = models.CharField(max_length=49, unique=True)
    motivo = models.CharField(max_length=300, blank=True)
    valor_total = models.PositiveIntegerField()
    estado_sri = models.CharField(max_length=12, choices=clase_estado, default='pendiente')
    numero_autorizacion = models.CharField(max_length=55, blank=True)
    fecha_autorizacion = models.DateTimeField(null=True, blank=True)
    xml_demo = models.TextField(blank=True)
    intentos = models.PositiveSmallIntegerField(default=0)
    mensajes_sri = models.TextField(blank=True)
    enviado_correo = models.BooleanField(default=False)
    sri_caja_pruebas = models.BooleanField(default=False)
    sri_firmado = models.BooleanField(default=False)
    sri_reserva_hasta = models.DateTimeField(null=True, blank=True)
    sri_automatico = models.BooleanField(default=False)
    sri_proximo_intento = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=['punto', 'tipo', 'secuencial'], name='secuencial_por_punto_tipo'),
            models.UniqueConstraint(fields=['venta', 'tipo'], name='comprobante_por_venta_tipo'),
        ]

    @property
    def numero(self):
        return f'{self.punto.local.codigo}-{self.punto.codigo}-{self.secuencial:09d}'

    @property
    def es_interno(self):
        return self.estado_sri == self.INTERNO

    @property
    def titulo(self):
        if self.es_interno:
            return 'Anulación de venta' if self.tipo == self.Tipo.NOTA else 'Comprobante interno'
        return f'{self.get_tipo_display()} de prueba'

    @property
    def estado_caja_sri(self):
        return {
            self.PENDIENTE: 'Pendiente',
            self.RECIBIDO: 'Recibida por el SRI',
            self.AUTORIZADO: 'Autorizada',
            self.RECHAZADO: 'Rechazada',
        }.get(self.estado_sri, '') if self.sri_caja_pruebas else ''

    @property
    def admite_anulacion(self):
        # Una factura electrónica solo se anula aquí ya autorizada: antes se anula en SRI en línea (ver anular_venta).
        estados = (self.AUTORIZADO,) if self.sri_caja_pruebas else (self.INTERNO, self.AUTORIZADO)
        return self.tipo == self.Tipo.FACTURA and self.estado_sri in estados


class RegistroAuditoriaQuerySet(models.QuerySet):
    def update(self, **kwargs):
        raise PermissionError('La bitácora de auditoría no admite modificaciones.')

    def delete(self):
        raise PermissionError('La bitácora de auditoría no admite borrados.')


class RegistroAuditoria(models.Model):
    """Bitácora de solo escritura: quién hizo qué, cuándo, desde dónde y quién lo autorizó."""
    fecha = models.DateTimeField(auto_now_add=True, db_index=True)
    empresa = models.ForeignKey(Empresa, null=True, blank=True, on_delete=models.PROTECT)
    local = models.ForeignKey(Local, null=True, blank=True, on_delete=models.PROTECT)
    punto = models.ForeignKey(PuntoEmision, null=True, blank=True, on_delete=models.PROTECT)
    operador = models.ForeignKey(Operador, null=True, blank=True, on_delete=models.PROTECT, related_name='acciones_auditadas')
    autorizado_por = models.ForeignKey(Operador, null=True, blank=True, on_delete=models.PROTECT, related_name='autorizaciones')
    accion = models.CharField(max_length=40, db_index=True)
    descripcion = models.CharField(max_length=300)
    datos = models.JSONField(default=dict, blank=True)
    ip = models.GenericIPAddressField(null=True, blank=True)

    objects = RegistroAuditoriaQuerySet.as_manager()

    class Meta:
        ordering = ['-pk']

    def save(self, *args, **kwargs):
        if self.pk is not None:
            raise PermissionError('La bitácora de auditoría no admite modificaciones.')
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise PermissionError('La bitácora de auditoría no admite borrados.')
