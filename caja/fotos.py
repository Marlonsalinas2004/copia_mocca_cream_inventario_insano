from io import BytesIO

from django.core.exceptions import ValidationError
from django.templatetags.static import static
from PIL import Image, ImageOps

from .peticiones import normalizar


FOTOS_MENU = frozenset("""
    helado-suave mocca americano latte cafe-leche matcha-caliente te espresso cortado
    flat-white arma-capuchino ice-latte choc-frio bubble-tea limonada-cafe cold-brew
    matcha matcha-berry matcha-mango fruppe arma-ice-latte nev-cafe nev-choc nev-oreo
    nev-brownie nev-arequipe nev-mocachip nev-maracuya nev-frutos nev-matcha
    nev-chocoavellana nev-mango nev-cocolimon nev-milo torta-choc tres-leches tiramisu
    cheese-frutos volteado cheese-maracuya cake-vainilla cake-marmol red-velvet
    torta-zanahoria sand-pollo sand-americano sand-italiano
""".split())

FOTOS_ANTERIORES = {
    'vainilla': 'vainilla', 'chocolate': 'chocolate', 'fresa': 'fresa', 'maracuya': 'maracuya',
    'copa mixta': 'copa-mixta', 'copa de chocolate': 'copa-chocolate',
    'batido de vainilla': 'batido-vainilla', 'batido de chocolate': 'batido-chocolate',
    'batido de fresa': 'batido-fresa', 'cafe americano': 'cafe-americano',
    'capuchino': 'capuchino', 'chocolate caliente': 'chocolate-caliente',
}

FOTOS_REUTILIZADAS = {'capuchino': 'capuchino', 'choc-caliente': 'chocolate-caliente'}


def foto_predeterminada(producto):
    codigo = producto.codigo.lower()
    if codigo.startswith('mc-'):
        clave = codigo[3:]
        if clave == 'espresso-doble':
            clave = 'espresso'
        if clave in FOTOS_MENU:
            return static(f'caja/fotos/menu/{clave}.webp')
        if clave in FOTOS_REUTILIZADAS:
            return static(f'caja/fotos/{FOTOS_REUTILIZADAS[clave]}.webp')
    foto = FOTOS_ANTERIORES.get(normalizar(producto.nombre))
    return static(f'caja/fotos/{foto}.webp') if foto else None


def preparar_foto(archivo):
    if not archivo or archivo.size > 8 * 1024 * 1024:
        raise ValidationError('Elige una foto de hasta 8 MB.')
    try:
        with Image.open(archivo, formats=('JPEG', 'PNG', 'WEBP')) as original:
            if original.width * original.height > 25_000_000:
                raise ValidationError('La foto supera los 25 megapíxeles.')
            foto = ImageOps.exif_transpose(original)
            foto.thumbnail((192, 192))
            miniatura = Image.new('RGB', foto.size, '#fff8f1')
            rgba = foto.convert('RGBA')
            miniatura.paste(rgba, mask=rgba.getchannel('A'))
            salida = BytesIO()
            miniatura.save(salida, format='JPEG', quality=84, optimize=True)
            return salida.getvalue()
    except (OSError, ValueError, SyntaxError, Image.DecompressionBombError) as exc:
        raise ValidationError('Elige una imagen JPG, PNG o WebP válida.') from exc
