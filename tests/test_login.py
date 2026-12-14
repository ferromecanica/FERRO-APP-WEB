"""La pantalla de ingreso: sin carteles de más, pero avisando los errores."""
import os
import re

os.environ['LOGIN_OBLIGATORIO'] = '1'

from wsgi import app
app.config['WTF_CSRF_ENABLED'] = False
assert app.config['LOGIN_OBLIGATORIO'], 'la prueba necesita el login prendido'
c = app.test_client()
carteles = lambda b: re.findall(r'class="flash flash-(\w+)">\s*(.*?)\s*</div>', b, re.S)

# ── Al mandarte al login no se avisa nada: el cartel se leía como un campo más ──
b = c.get('/administracion/', follow_redirects=True).get_data(as_text=True)
assert carteles(b) == [], carteles(b)
assert 'Ingresá para continuar' not in b
assert 'Contraseña' in b and 'Ingresar' in b, 'tiene que verse el formulario'

# ── Pero un error sí se avisa ──
b = c.post('/login', data={'email': 'nadie@ejemplo.com', 'password': 'loquesea'},
           follow_redirects=True).get_data(as_text=True)
assert ('error', 'Usuario o contraseña incorrectos.') in carteles(b), carteles(b)

# ── Se puede ingresar con un usuario corto, no solo con un email ──
import getpass
import secrets
from app.extensions import db
from app.models import Usuario
assert 'type="email"' not in b
clave, corto = secrets.token_hex(8), 'x' + secrets.token_hex(2)
respuestas = [clave, 'otra cosa', clave, clave]
getpass.getpass = lambda *_: respuestas.pop(0)
alta = lambda: app.test_cli_runner().invoke(args=['crear-usuario', '--rol', 'MEC'], input=f'{corto.upper()}\nBruno Prueba\n')
assert 'no coinciden' in alta().output
r = alta()
assert 'creado' in r.output, r.output
b = c.post('/login', data={'email': corto.upper(), 'password': clave}, follow_redirects=True).get_data(as_text=True)
assert '/mecanico/comprar' in b

print('LOGIN OK')
