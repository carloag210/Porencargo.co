import cloudinary
import cloudinary.uploader
from flask import flash, Flask, request, render_template, redirect, url_for, session, jsonify
from extencions import db, init_extencions, login_manager
from models import User, Paquete, EstadoPaquete, FotoPaquete, Direccion, Producto, SolicitudDespacho, SolicitudDespachoPaquete
from config import Config
from itsdangerous import URLSafeTimedSerializer
from flask_login import login_user, logout_user, login_required, current_user
from werkzeug.security import check_password_hash, generate_password_hash
from auth.decorators import admin_required
from flask import send_from_directory
from werkzeug.utils import secure_filename
from datetime import timedelta
import unicodedata
import requests
import json
import http.client
import os
from dotenv import load_dotenv

load_dotenv()
TURNSTILE_SECRET_KEY = os.getenv("TURNSTILE_SECRET_KEY")
cloudinary.config(
    cloud_name = os.environ.get("CLOUDINARY_CLOUD_NAME"),
    api_key    = os.environ.get("CLOUDINARY_API_KEY"),
    api_secret = os.environ.get("CLOUDINARY_API_SECRET"),
    secure     = True
)

# ---------------- Configuración Brevo ----------------

BREVO_API_KEY = os.getenv("BREVO_API_KEY")
BREVO_SENDER_EMAIL = os.getenv("BREVO_SENDER_EMAIL", "logistica@porencargo.co")
BREVO_SENDER_NAME = os.getenv("BREVO_SENDER_NAME", "PorEncargo")
BREVO_URL = "https://api.brevo.com/v3/smtp/email"


def send_email(subject: str, recipient: str, body: str = "",
               sender_name: str = BREVO_SENDER_NAME,
               sender_email: str = BREVO_SENDER_EMAIL,
               html_content: str = None):
    """
    Envía un correo usando la API de Brevo vía http.client.
    """
    if not BREVO_API_KEY:
        msg = "BREVO_API_KEY no configurada"
        print("Error enviando email:", msg)
        return False, msg

    conn = http.client.HTTPSConnection("api.brevo.com")

    payload_dict = {
        "sender": {"name": sender_name, "email": sender_email},
        "to": [
            {"email": recipient},
            {"email": "logistica@porencargo.co"}
        ],
        "subject": subject
    }

    # 👇 ESTA ES LA PARTE IMPORTANTE
    if html_content:
        payload_dict["htmlContent"] = html_content
    else:
        payload_dict["textContent"] = body

    payload = json.dumps(payload_dict, ensure_ascii=False).encode("utf-8")

    headers = {
        "accept": "application/json",
        "api-key": BREVO_API_KEY,
        "content-type": "application/json; charset=utf-8",
    }

    try:
        conn.request("POST", "/v3/smtp/email", body=payload, headers=headers)
        res = conn.getresponse()
        data = res.read().decode("utf-8")

        if res.status in (200, 201):
            return True, data
        else:
            print(f"❌ Error enviando email: {res.status} - {data}")
            return False, data

    except Exception as e:
        print("⚠️ Excepción enviando email:", str(e))
        return False, str(e)

    finally:
        conn.close()
        
def verify_turnstile(token, remote_ip):
    url = "https://challenges.cloudflare.com/turnstile/v0/siteverify"

    data = {
        "secret": TURNSTILE_SECRET_KEY,
        "response": token,
        "remoteip": remote_ip
    }

    try:
        response = requests.post(url, data=data)
        result = response.json()
        return result.get("success", False)

    except Exception as e:
        print("Error validando Turnstile:", e)
        return False  

def obtener_trm():
    url = "https://www.datos.gov.co/resource/32sa-8pi3.json"

    params = {
        "$limit": 1,
        "$order": "vigenciadesde DESC"
    }

    try:
        respuesta = requests.get(url, params=params, timeout=5)
        respuesta.raise_for_status()

        datos = respuesta.json()

        if datos:
            return float(datos[0]["valor"])

    except Exception as e:
        print(f"Error obteniendo TRM: {e}")

    return None

def calcular_importacion_estimada(
    peso_total,
    valor_total_usd,
    es_valle_aburra=False,
    tipo_entrega=None
):
    """
    Calcula el costo estimado de importación.

    Reglas:
    - Servicio: 14.000 COP por libra.
    - Impuesto de aduana: 10% si el valor total supera USD 200.
    - Valle de Aburrá:
        - Domicilio: 15.000 COP
        - Recoger: 0 COP
    - Fuera del Valle de Aburrá:
        - Envío según tabla de peso.
    - Sin dirección:
        - Se utiliza la tarifa normal según peso.
    """

    # Convertir valores de forma segura
    peso_total = float(peso_total or 0)
    valor_total_usd = float(valor_total_usd or 0)

    # TRM actual
    trm = obtener_trm()

    if not trm:
        return None

    # Servicio por peso
    servicio = peso_total * 14000

    # Impuesto de aduana
    impuesto_usd = 0

    if valor_total_usd > 200:
        impuesto_usd = valor_total_usd * 0.10

    impuesto_cop = impuesto_usd * trm

    # ==========================================
    # TARIFA DE ENVÍO
    # ==========================================

    envio = 0

    # Cliente del Valle de Aburrá
    if es_valle_aburra:

        if tipo_entrega == "domicilio":
            envio = 15000

        elif tipo_entrega == "recoger":
            envio = 0

        else:
            # Antes de que el cliente seleccione una modalidad,
            # no agregamos ningún costo de envío.
            envio = 0

    # Cliente fuera del Valle de Aburrá
    else:

        if peso_total >= 10:
            envio = 0

        elif peso_total >= 9:
            envio = 37500

        elif peso_total >= 8:
            envio = 36500

        elif peso_total >= 7:
            envio = 35000

        elif peso_total >= 6:
            envio = 33500

        elif peso_total >= 5:
            envio = 32000

        elif peso_total >= 4:
            envio = 25000

        elif peso_total >= 1:
            envio = 22000

    # Total
    total_cop = servicio + impuesto_cop + envio

    return {
        "peso_total": round(peso_total, 2),
        "valor_total_usd": round(valor_total_usd, 2),
        "trm": round(trm, 2),
        "servicio": round(servicio, 2),
        "impuesto_usd": round(impuesto_usd, 2),
        "impuesto_cop": round(impuesto_cop, 2),
        "envio": round(envio, 2),
        "total_cop": round(total_cop, 2),

        # Información que utilizaremos en el frontend
        "es_valle_aburra": es_valle_aburra,
        "tipo_entrega": tipo_entrega
    }

# ---------------- Config Flask ----------------
app = Flask(__name__, static_folder='assets', template_folder='templates')
app.config.from_object(Config)

# 👇 AQUÍ
serializer = URLSafeTimedSerializer(app.config["SECRET_KEY"])

# --- Config DB Railway ---
app.config['SQLALCHEMY_DATABASE_URI'] = os.getenv("DATABASE_LINK")

# Fix si Railway devuelve postgres:// en vez de postgresql://
if app.config['SQLALCHEMY_DATABASE_URI'] and app.config['SQLALCHEMY_DATABASE_URI'].startswith("postgres://"):
    app.config['SQLALCHEMY_DATABASE_URI'] = app.config['SQLALCHEMY_DATABASE_URI'].replace("postgres://", "postgresql://", 1)

# Forzar SSL en la conexión
app.config['SQLALCHEMY_ENGINE_OPTIONS'] = {
    "connect_args": {"sslmode": "require"}
}

app.config['UPLOAD_FOLDER'] = 'assets/img_productos'

db.init_app(app)
login_manager.init_app(app)

with app.app_context():
    db.create_all()

app.secret_key = app.config["SECRET_KEY"]
app.permanent_session_lifetime = timedelta(days=7) 


# ----------------- Rutas -----------------

@app.route('/favicon.ico')
def favicon():
    return send_from_directory(
        app.root_path,
        'favicon.ico',
        mimetype='image/vnd.microsoft.icon'
    )

@app.route('/')
def index():
    return render_template('index.html')

@app.route('/rastrea_tu_orden')
def rastrea_tu_orden():
    return render_template('rastrea_tu_orden.html')

@app.route('/producto/<int:id>')
def producto_detalle(id):
    producto = Producto.query.get_or_404(id)
    return render_template('producto_detalle.html', producto=producto)

@app.route('/admin_panel_add_productos')
@admin_required
def admin_panel_add_productos():
    return render_template("admin_panel_add_productos.html")

@app.route('/admin/ver-como/<int:user_id>')
@admin_required
def ver_como_cliente(user_id):

    usuario = User.query.get_or_404(user_id)

    # Guardar quién era el administrador
    session["admin_original"] = current_user.id

    # Iniciar sesión como el cliente
    login_user(usuario, remember=False, force=True)

    flash(f"Ahora estás viendo la cuenta de {usuario.user_first_name}", "info")

    return redirect(url_for("pedidos_del_usuario"))
    
@app.route('/admin/volver')
def volver_admin():

    admin_id = session.get("admin_original")

    if admin_id is None:
        return redirect(url_for("index"))

    admin = User.query.get_or_404(admin_id)

    logout_user()
    session.pop("admin_original", None)

    login_user(admin, remember=False, force=True)

    flash("Has regresado al panel de administrador.", "success")

    return redirect(url_for("admin_panel_ver_usuarios"))

@app.route('/admin_panel_ver_usuarios')
@admin_required
def admin_panel_ver_usuarios():
    usuarios = User.query.all()
    paquetes = Paquete.query.all()
    productos= Producto.query.all()
    estados_posibles = list(EstadoPaquete)
    return render_template(
        'admin_panel_ver_usuarios.html', 
        usuarios=usuarios, 
        paquetes=paquetes,
        estados_posibles=estados_posibles,
        productos=productos
    )
@app.route('/admin/paqueteria')
@admin_required
def admin_paqueteria():

    paquetes = (
        Paquete.query
        .join(User)
        .order_by(Paquete.id.desc())
        .all()
    )

    usuarios = (
        User.query
        .filter_by(is_admin=False)
        .order_by(User.user_first_name.asc())
        .all()
    )

    estados_posibles = list(EstadoPaquete)

    return render_template(
        'admin_paqueteria.html',
        paquetes=paquetes,
        usuarios=usuarios,
        estados_posibles=estados_posibles
    )
@app.route('/admin/paqueteria/registrar', methods=['GET', 'POST'])
@admin_required
def admin_registrar_paquete():

    if request.method == 'POST':

        nombre = request.form['nombre']
        precio = request.form['precio']
        numero_guia = request.form['numero_guia']
        peso = request.form['peso']
        estado_str = request.form['estado']
        id_user = int(request.form['id_user'])
        fecha_recibido = request.form.get('fecha_recibido') or None
        imagenes = request.files.getlist("imagenes")

        estado = EstadoPaquete[estado_str]

        nuevo_paquete = Paquete(
            nombre=nombre,
            precio=precio,
            numero_guia=numero_guia,
            peso=peso,
            estado=estado,
            id_user=id_user,
            fecha_recibido=fecha_recibido
        )

        db.session.add(nuevo_paquete)
        db.session.commit()

        # Subir fotografías a Cloudinary
        for i, imagen in enumerate(imagenes):

            if not imagen or imagen.filename == "":
                continue

            subida = cloudinary.uploader.upload(
                imagen,
                folder="porencargo/paquetes"
            )

            foto = FotoPaquete(
                paquete_id=nuevo_paquete.id,
                url=subida["secure_url"],
                principal=(i == 0)
            )

            db.session.add(foto)

        db.session.commit()

        flash("Paquete registrado correctamente", "success")

        return redirect(url_for("admin_paqueteria"))

    usuarios = (
        User.query
        .filter_by(is_admin=False)
        .order_by(User.user_first_name.asc())
        .all()
    )

    estados_posibles = list(EstadoPaquete)

    return render_template(
        "admin_registrar_paquete.html",
        usuarios=usuarios,
        estados_posibles=estados_posibles
    )

@app.route('/admin_panel_modificar_productos/<int:id>', methods=['GET', 'POST'])
@admin_required
def admin_panel_modificar_productos(id):
    producto = Producto.query.get_or_404(id)

    if request.method == 'POST':
        producto.nombre = request.form['nombre']
        producto.precio = request.form['precio']
        producto.peso = request.form['peso']
        producto.categoria = request.form['categoria']

        # Procesar imágenes nuevas
        imagenes = request.files.getlist("imagenes")

        for imagen in imagenes:
            if imagen and imagen.filename != "":
                try:
                    # Configuración preventiva por si acaso
                    if not cloudinary.config().api_key:
                        cloudinary.config(
                            cloud_name = os.environ.get("CLOUDINARY_CLOUD_NAME"), 
                            api_key = os.environ.get("CLOUDINARY_API_KEY"), 
                            api_secret = os.environ.get("CLOUDINARY_API_SECRET"),
                            secure = True
                        )
                    
                    # SUBIDA A CLOUDINARY
                    upload_result = cloudinary.uploader.upload(imagen, folder="productos")
                    producto.imagen = upload_result['secure_url'] 
                except Exception as e:
                    print(f"Error subiendo a Cloudinary: {e}")

        db.session.commit()
        return redirect(url_for('admin_panel'))
@app.route('/admin/recepcion')
@admin_required
def admin_recepcion():
    return render_template('admin_recepcion.html')
    return render_template('admin_panel_modificar_productos.html', producto=producto)

@app.route('/calculadora')  
def calculadora():
    return render_template("calculadora.html")

@app.route('/add_productos', methods=['GET', 'POST'])
def add_productos():
    if request.method == 'POST':
        nombre = request.form['nombre']
        precio = request.form['precio']
        peso = request.form['peso']
        categoria = request.form['categoria']
        imagen = request.files.get('imagen')

        ruta_imagen = None
        if imagen and imagen.filename != '':
            try:
                upload_result = cloudinary.uploader.upload(imagen, folder="productos")
                ruta_imagen = upload_result['secure_url']
            except Exception as e:
                print(f"Error subiendo a Cloudinary: {e}")
                return f"Error de Cloudinary: {e}", 500

        # 👈 nuevo_producto FUERA del if/try, al mismo nivel que ruta_imagen
        nuevo_producto = Producto(
            nombre=nombre,
            precio=precio,
            peso=peso,
            imagen=ruta_imagen,
            categoria=categoria
        )

        db.session.add(nuevo_producto)
        db.session.commit()
        return redirect(url_for('admin_panel_add_productos'))
    return render_template('admin_panel_add_productos.html')
    
@app.route('/admin/editar_usuario/<int:id>', methods=['GET', 'POST'])
@admin_required
def admin_editar_usuario(id):
    usuario = User.query.get_or_404(id)

    if request.method == 'POST':
        usuario.user_first_name = request.form['nombre']
        usuario.user_last_name = request.form['apellido']
        usuario.email = request.form['email']
        usuario.number = request.form['numero']

        db.session.commit()
        return redirect(url_for('admin_panel_ver_usuarios'))

    return render_template('admin_editar_usuario.html', usuario=usuario)

@app.route('/admin/eliminar_usuario/<int:id>', methods=['GET','POST'])
@admin_required
def admin_eliminar_usuario(id):
    usuario = User.query.get_or_404(id)
    if request.method == 'GET':
        db.session.delete(usuario)
        db.session.commit()
        return redirect(url_for('admin_panel_ver_usuarios'))

@app.route('/admin/pedidos_usuario/<int:user_id>')
@admin_required
def admin_ver_pedidos_usuario(user_id):
    usuario = User.query.get_or_404(user_id)
    paquetes_usuario = Paquete.query.filter_by(id_user=usuario.id).order_by(Paquete.prealerta.desc()).all()
    estados_posibles = list(EstadoPaquete)
    return render_template('admin_pedidos_usuario.html', usuario=usuario, paquetes=paquetes_usuario, estados_posibles=estados_posibles)
    
@app.route('/admin/direcciones_usuario/<int:user_id>')
@admin_required
def admin_ver_direcciones_usuario(user_id):
    usuario = User.query.get_or_404(user_id)
    direcciones_usuario = usuario.direcciones
    return render_template('admin_direcciones_usuario.html', usuario=usuario, direcciones=direcciones_usuario)

@app.route('/admin/crear_paquete/<int:user_id>', methods=['GET', 'POST'])
@admin_required
def crear_paquete(user_id):

    if request.method == 'POST':

        nombre = request.form['nombre']
        precio = request.form['precio']
        numero_guia = request.form['numero_guia']
        peso = request.form['peso']
        estado_str = request.form['estado']
        id_user = int(request.form['id_user'])
        fecha_recibido = request.form.get('fecha_recibido') or None
        imagenes = request.files.getlist("imagenes")

        estado = EstadoPaquete[estado_str]

        nuevo_paquete = Paquete(
            nombre=nombre,
            precio=precio,
            numero_guia=numero_guia,
            peso=peso,
            estado=estado,
            id_user=id_user,
            fecha_recibido=fecha_recibido
        )
        db.session.add(nuevo_paquete)
        print("ID USER:", id_user)
        print("NOMBRE:", nombre)
        db.session.commit()

               # Subir fotografías a Cloudinary
        for i, imagen in enumerate(imagenes):

            if imagen.filename == "":
                continue

            subida = cloudinary.uploader.upload(
                imagen,
                folder="porencargo/paquetes"
            )

            foto = FotoPaquete(
                paquete_id=nuevo_paquete.id,
                url=subida["secure_url"],
                principal=(i == 0)
            )

            db.session.add(foto)

        db.session.commit()

        flash("Paquete creado correctamente", "success")

        return redirect(
            url_for("admin_ver_pedidos_usuario", user_id=id_user)
        )

    usuario = User.query.get_or_404(user_id)
    estados_posibles = list(EstadoPaquete)

    return render_template(
        "admin_pedidos_usuario.html",
        usuario=usuario,
        estados_posibles=estados_posibles
    )
    
@app.route('/admin/subir_fotos/<int:paquete_id>', methods=['POST'])
@admin_required
def subir_fotos_paquete(paquete_id):

    paquete = Paquete.query.get_or_404(paquete_id)
    imagenes = request.files.getlist("imagenes")

    for i, imagen in enumerate(imagenes):

        if imagen.filename == "":
            continue

        subida = cloudinary.uploader.upload(
            imagen,
            folder="porencargo/paquetes"
        )

        foto = FotoPaquete(
            paquete_id=paquete.id,
            url=subida["secure_url"],
            principal=(i == 0)
        )

        db.session.add(foto)

    db.session.commit()

    flash("Fotografías agregadas correctamente", "success")

    return redirect(
        url_for("admin_ver_pedidos_usuario", user_id=paquete.id_user)
    )

from datetime import datetime


@app.route('/admin/actualizar_estado', methods=['POST'])
@admin_required
def actualizar_estado():

    paquete_id = request.form.get('paquete_id')
    nuevo_estado_str = request.form.get('nuevo_estado')
    p_nombre = request.form.get('nombre')
    p_precio = request.form.get('precio')
    p_numero_guia = request.form.get('numero_guia')
    p_peso = request.form.get('peso')
    fecha_recibido = request.form.get('fecha_recibido')

    paquete = Paquete.query.get(paquete_id)

    if paquete is None:
        return "Paquete no encontrado", 404

    estado_anterior = (
        paquete.estado.name if paquete.estado else "Sin estado"
    )

    try:
        # Actualizar información del paquete
        paquete.estado = EstadoPaquete(nuevo_estado_str)
        paquete.nombre = p_nombre
        paquete.precio = p_precio
        paquete.numero_guia = p_numero_guia
        paquete.peso = p_peso

        if fecha_recibido:
            paquete.fecha_recibido = datetime.strptime(
                fecha_recibido, "%Y-%m-%d"
            ).date()

        # Guardar primero los cambios en la base de datos
        db.session.commit()
        print(f"Estado actualizado correctamente. Paquete ID: {paquete.id}")

    except Exception as e:
        db.session.rollback()
        print(f"ERROR actualizando el paquete {paquete_id}: {e}")
        flash("No fue posible actualizar el paquete.", "error")
        return redirect(request.referrer or url_for("admin_panel"))

    # Preparar y enviar la notificación por separado
    try:
        # Si no hay fecha de recepción, usar la fecha actual
        fecha_notificacion = (
            paquete.fecha_recibido.strftime("%d/%m/%Y")
            if paquete.fecha_recibido
            else datetime.now().strftime("%d/%m/%Y")
        )

        html_user = render_template(
            "mails/estado_paquete.html",
            nombre_usuario=paquete.usuario.user_first_name,
            nombre_paquete=paquete.nombre,
            guia=paquete.numero_guia or "N/A",
            peso=paquete.peso,
            estado_anterior=estado_anterior.replace(
                "_", " "
            ).title(),
            estado_nuevo=paquete.estado.value,
            fecha_notificacion=fecha_notificacion
        )

        ok, resp = send_email(
            subject=f"📦 Tu paquete ahora está en {paquete.estado.value}",
            recipient=paquete.usuario.email,
            html_content=html_user
        )

        print(
            f"RESULTADO CORREO | Paquete: {paquete.id} | "
            f"Destino: {paquete.usuario.email} | "
            f"Éxito: {ok} | Respuesta Brevo: {resp}"
        )

        if not ok:
            print(f"ERROR BREVO enviando correo: {resp}")

    except Exception as e:
        print(
            f"ERROR preparando o enviando correo del paquete "
            f"{paquete_id}: {e}"
        )

    return redirect(request.referrer or url_for("admin_panel"))

        
@app.route('/marcar_consolidar', methods=['POST'])
@login_required
def marcar_consolidar():
    paquete_id = request.form.get("paquete_id")
    paquete = Paquete.query.get_or_404(paquete_id)
    if paquete.id_user != current_user.id:
        return {"success": False, "error": "No tienes permisos"}, 403
    paquete.consolidar = bool(request.form.get("consolidar"))
    db.session.commit()
    return {"success": True, "consolidar": paquete.consolidar}

@app.route('/calcular_importacion', methods=['POST'])
@login_required
def calcular_importacion():

    peso_total = request.form.get("peso_total", 0)
    valor_total_usd = request.form.get("valor_total_usd", 0)

    # Tipo de entrega:
    # - domicilio
    # - recoger
    # - None = todavía no ha seleccionado
    tipo_entrega = request.form.get("tipo_entrega")

    # ==========================================
    # VERIFICAR CIUDAD DEL CLIENTE
    # ==========================================

    direccion = Direccion.query.filter_by(
        id_user=current_user.id
    ).first()

    es_valle_aburra = False

    if direccion and direccion.ciudad:

        ciudad = direccion.ciudad.strip().lower()

        ciudad_normalizada = ''.join(
            c for c in unicodedata.normalize('NFD', ciudad)
            if unicodedata.category(c) != 'Mn'
        )

        if ciudad_normalizada in {
            "medellin",
            "bello",
            "envigado",
            "itagui",
            "sabaneta",
            "la estrella",
            "caldas",
            "copacabana",
            "girardota",
            "barbosa"
        }:
            es_valle_aburra = True
    # ==========================================
    # CALCULAR IMPORTACIÓN
    # ==========================================

    resultado = calcular_importacion_estimada(
        peso_total,
        valor_total_usd,
        es_valle_aburra,
        tipo_entrega
    )

    if resultado is None:
        return {
            "success": False,
            "error": "No fue posible obtener la TRM"
        }, 500

    return {
        "success": True,
        "resultado": resultado
    }
@app.route('/nueva_direccion', methods=['POST'])
@login_required
def nueva_direccion():
    id_user=current_user.id
    pais = request.form['pais']
    ciudad = request.form['ciudad']
    direccion = request.form['direccion']
    codigo_postal = request.form['codigo_postal']
    name = request.form['name']

    new_direccion = Direccion(
        id_user=id_user,
        pais=pais,
        ciudad=ciudad,
        direccion=direccion,
        codigo_postal=codigo_postal,
        name=name)
    
    db.session.add(new_direccion)
    db.session.commit()
    return redirect('/direcciones')
    
@app.route('/editar_direccion/<int:id>', methods=['GET', 'POST'])
@login_required
def editar_direccion(id):

    direccion = Direccion.query.get_or_404(id)

    if direccion.id_user != current_user.id:
        flash("No tienes permiso para editar esta dirección", "error")
        return redirect(url_for('direcciones'))

    if request.method == 'POST':

        direccion.pais = request.form['pais']
        direccion.ciudad = request.form['ciudad']
        direccion.direccion = request.form['direccion']
        direccion.codigo_postal = request.form['codigo_postal']
        direccion.name = request.form['name']

        db.session.commit()

        return redirect(url_for('direcciones'))

    return render_template(
        'editar_direccion.html',
        direccion=direccion
    )

@app.route('/eliminar_producto/<int:id>', methods=['POST'])
@admin_required
def eliminar_producto(id):
    producto = Producto.query.get_or_404(id)
    db.session.delete(producto)
    db.session.commit()
    return redirect(url_for('admin_panel'))

@app.route('/eliminar_paquete/<int:id>', methods=['POST'])
@admin_required
def eliminar_paquete(id):
    paquete = Paquete.query.get_or_404(id)
    db.session.delete(paquete)
    db.session.commit()
    flash('Paquete eliminado correctamente.', 'success')
    return redirect(request.referrer or url_for('admin_panel'))

@app.route('/eliminar_direccion/<int:id>', methods=['POST'])
@login_required
def eliminar_direccion(id):
    direccion = Direccion.query.get_or_404(id)
    if direccion.id_user != current_user.id:
        flash("No tienes permiso para eliminar esta dirección", "error")
        return redirect(url_for('direcciones'))
    db.session.delete(direccion)
    db.session.commit()
    return redirect(url_for('direcciones'))

@app.route('/registro', methods=['GET', 'POST'])
def registro():

    # Si alguien entra por https://porencargo.co/registro
    if request.method == "GET":
        return render_template("login_register.html", modo="registro")

    # ===== Registro del formulario =====
    turnstile_token = request.form.get("cf-turnstile-response")

    if not turnstile_token:
        flash("Completa la verificación de seguridad", "error")
        return redirect(url_for("registro"))

    if not verify_turnstile(turnstile_token, request.remote_addr):
        flash("Verificación de seguridad inválida", "error")
        return redirect(url_for("registro"))

    # ... aquí continúa todo tu código actual de registro
        
    user_first_name = request.form['user_first_name']
    user_last_name = request.form['user_last_name']
    email = request.form['email']
    number = request.form['number']
    password_plana = request.form['password']
    password_hasheada = generate_password_hash(password_plana)

    usuario_existente_email = User.query.filter_by(email=email).first()
    if usuario_existente_email :
        flash('este correo ya ha sido registrado','error')
        return redirect(url_for("registro"))
    
    usuario_existente_number = User.query.filter_by(number=number).first()
    if usuario_existente_number:
        flash('este numero ya ha sido registrado','error')
        return redirect(url_for("registro"))
    
    nuevo_usuario = User(
        user_first_name=user_first_name, 
        user_last_name=user_last_name, 
        email=email, 
        number=number,
        password=password_hasheada)
    
    db.session.add(nuevo_usuario)
    db.session.commit()

    subject_admin = "Nuevo usuario registrado"

    body_admin = render_template(
        "mails/nuevo_registro_admin.html",
        user_first_name=user_first_name,
        user_last_name=user_last_name,
        email=email,
    )

    ok, resp = send_email(
    subject=subject_admin,
    recipient="carloag210@hotmail.com",
    html_content=body_admin,
)
    if not ok:
        print("Error notificando admin:", resp)
        flash(
            "Usuario creado, pero hubo un problema notificando al administrador",
            "warning",
        )

        # --- Correo HTML de bienvenida ---
    subject_user = "¡Tu casillero internacional ya está listo!"

    mensaje_bienvenida = render_template(
        "mails/bienvenida.html",
        usuario=nuevo_usuario,
    )

    ok2, resp2 = send_email(
    subject=subject_user,
    recipient=nuevo_usuario.email,
    html_content=mensaje_bienvenida,
)
    if not ok2:
        print("Error enviando bienvenida al usuario:", resp2)
        flash(
            "Usuario creado, pero hubo un problema enviando el correo de bienvenida",
            "warning",
        )

    flash("Usuario registrado con éxito", "success")
    return redirect(url_for("login"))
 

@app.route('/login', methods=['GET', 'POST'])
def login():

    if request.method == 'GET':
        return render_template("login_register.html", modo="login")

    email = request.form['email']
    password = request.form['password']

    user = User.query.filter_by(email=email).first()

    if user and check_password_hash(user.password, password):
        session.permanent = True
        login_user(user, remember=True)

        if user.is_admin:
            return redirect('/admin')

        flash("Bienvenido a su Cuenta", "success")
        return redirect('/pedidos_del_usuario')

    flash("Contraseña incorrecta", "error")
    return redirect(url_for("login"))

@app.route("/login-preview")
def login_preview():
    return render_template("login_mobile_preview.html", modo="login")

@app.route('/olvide_password', methods=['GET', 'POST'])
def olvide_password():

    if request.method == 'POST':

        email = request.form.get('email')
        usuario = User.query.filter_by(email=email).first()

        if usuario:

            token = serializer.dumps(usuario.email, salt="reset-password")

            enlace = url_for(
                "reset_password",
                token=token,
                _external=True
            )

            html_body = f"""
            <h2>Recuperar contraseña</h2>

            <p>Hola {usuario.user_first_name},</p>

            <p>Recibimos una solicitud para restablecer la contraseña de tu cuenta en <b>PorEncargo.co</b>.</p>

            <p>
                <a href="{enlace}"
                   style="background:#2563EB;color:#FFFFFF;padding:14px 22px;border-radius:8px;text-decoration:none;font-weight:bold;display:inline-block;">
                    Restablecer contraseña
                </a>
            </p>

            <p>Este enlace será válido durante <b>30 minutos</b>.</p>
            """

            send_email(
    subject="Recuperación de contraseña | PorEncargo.co",
    recipient=usuario.email,
    html_content=html_body
)

            flash(
                "Revisa tu correo. Hemos enviado el enlace de recuperación.",
                "success"
            )

        else:
            flash(
                "No encontramos una cuenta con ese correo.",
                "danger"
            )

        return redirect(url_for('olvide_password'))

    return render_template('olvide_password.html')

@app.route('/reset_password/<token>', methods=['GET', 'POST'])
def reset_password(token):

    try:
        email = serializer.loads(
            token,
            salt="reset-password",
            max_age=1800
        )

    except Exception:
        flash("El enlace expiró o no es válido.", "danger")
        return redirect(url_for("login"))

    usuario = User.query.filter_by(email=email).first()

    if request.method == "POST":

        nueva_password = request.form.get("password")

        if not nueva_password:
            return render_template("reset_password.html")

        usuario.password = generate_password_hash(nueva_password)

        db.session.commit()

        flash(
            "Tu contraseña fue actualizada correctamente.",
            "success"
        )

        return redirect(url_for("login"))

    return render_template("reset_password.html")

@app.route('/logout')
def logout():
    logout_user()
    flash("Hasta Pronto","success")
    return redirect(url_for("login"))

@app.route('/pedidos_del_usuario')
@login_required
def pedidos_del_usuario():

    paquetes_usuario = current_user.paquetes

    total = len(paquetes_usuario)

    entregados = sum(
    1 for p in paquetes_usuario
    if p.estado.value == "Despachado a tú Dirección"
)

    en_transito = total - entregados

    peso_total = 0

    for p in paquetes_usuario:
        try:
            peso_total += float(p.peso or 0)
        except:
            pass

    return render_template(
        "pedidos_usuario.html",
        paquetes=paquetes_usuario,
        total=total,
        entregados=entregados,
        en_transito=en_transito,
        peso_total=round(peso_total, 2)
    )
@app.route('/direcciones')
@login_required
def direcciones():
    direcciones_lugares = current_user.direcciones
    return render_template('mis_direcciones.html', direccioness=direcciones_lugares)

@app.route('/info')
@login_required
def info():
    return render_template("informa.html", user=current_user)

@app.route('/editar_usuario', methods=['GET', 'POST'])
@login_required
def editar_usuario():
    if request.method == 'POST':
        current_user.user_first_name = request.form['user_first_name']
        current_user.user_last_name = request.form['user_last_name']
        current_user.email = request.form['email']
        current_user.number = request.form['number']
        db.session.commit()
        flash('Información actualizada correctamente', 'success')
        return redirect(url_for('pedidos_del_usuario'))

    return render_template('editar_usuario.html', user=current_user)

@app.route("/mi_bodega")
@login_required
def mi_bodega():

    paquetes = Paquete.query.filter_by(
        id_user=current_user.id
    ).all()

    return render_template(
        "mi_bodega.html",
        paquetes=paquetes
    )

@app.route("/rastrear", methods=["GET", "POST"])
def rastrear_pedido():
    paquete = None 
    if request.method == "POST":
        email = request.form.get("email")
        numero_guia = request.form.get("numero_guia")

        usuario_email = User.query.filter_by(email=email).first()
        if not usuario_email:
            flash('usuario no existe','error')
            return render_template("rastrea_tu_orden.html", paquete=None)   
        paquete = Paquete.query.filter_by(numero_guia=numero_guia, id_user=usuario_email.id).first()
        if not paquete:
            flash('Paquete no encontrado para este usuario','error')
            return render_template("rastrea_tu_orden.html")   

        return render_template("rastrea_tu_orden.html", paquete=paquete)

    return render_template("rastrea_tu_orden.html", paquete=None)

@app.route('/admin')
@login_required
@admin_required
def admin_panel():
    usuarios = User.query.all()
    paquetes = Paquete.query.all()
    productos= Producto.query.all()
    estados_posibles = list(EstadoPaquete)
    return render_template(
        'admin_panel.html', 
        usuarios=usuarios, 
        paquetes=paquetes,
        estados_posibles=estados_posibles,
        productos=productos
    )

@app.route('/add_prealerta')
@login_required
def add_prealerta():
    estados_posibles = list(EstadoPaquete)
    return render_template("use_prealertar.html", estados_posibles=estados_posibles)

@app.route('/usuario/crear_paquete', methods=['GET', 'POST'])
@login_required
def crear_paquete_usuario():
    user = current_user

    if request.method == 'POST':
        nombre = request.form['nombre']
        numero_guia = request.form['numero_guia']
        precio = request.form['precio']
        peso = request.form['peso']
        estado = EstadoPaquete[request.form['estado']]

        # Evitar guías duplicadas
        numero_guia_existente = Paquete.query.filter_by(
            numero_guia=numero_guia
        ).first()

        if numero_guia_existente:
            flash('Este número de guía ya ha sido utilizado', 'error')
            return redirect('/add_prealerta')

        # Crear prealerta
        nuevo_paquete = Paquete(
            nombre=nombre,
            numero_guia=numero_guia,
            precio=precio,
            peso=peso,
            id_user=current_user.id,
            estado=estado,
            prealerta=True
        )

        db.session.add(nuevo_paquete)
        db.session.commit()

        # ==========================================
        # CORREO AL ADMINISTRADOR
        # ==========================================

        subject_paquete = "Nueva prealerta registrada"

    body_paquete = render_template(
        "mails/nueva_prealerta_admin.html",
        user=user,
        paquete=nuevo_paquete,
    )

    ok3, resp3 = send_email(
    subject=subject_paquete,
    recipient="carloag210@hotmail.com",
    html_content=body_paquete
)

    if not ok3:
        print("Error notificando admin:", resp3)
        flash(
            "Prealerta creada, pero hubo un problema notificando al administrador",
            "warning"
        )

            # ==========================================
    # CORREO AL CLIENTE (HTML)
    # ==========================================

    html_prealerta = render_template(
        "mails/prealerta.html",
        usuario=user,
        paquete=nuevo_paquete,
    )

    ok_user, resp_user = send_email(
    subject="Tu prealerta fue registrada correctamente 📦",
    recipient=user.email,
    html_content=html_prealerta
)

    print("ENVÍO CLIENTE:", user.email, "|", ok_user, "|", resp_user)

    if not ok_user:
        print("Error notificando usuario:", resp_user)

    flash("Prealerta registrada correctamente", "success")
    return redirect(url_for("pedidos_del_usuario"))

    # GET → mostrar formulario
    estados_posibles = list(EstadoPaquete)

    return render_template(
        'pedidos_usuario.html',
        estados_posibles=estados_posibles,
        usuario=user
    )

# Solicitudes logísticas (sin contabilidad)
import math
import secrets
from sqlalchemy.exc import IntegrityError

def token_despacho():
    if 'csrf_despacho' not in session:
        session['csrf_despacho'] = secrets.token_urlsafe(32)
    return session['csrf_despacho']

@app.context_processor
def contexto_despacho():
    return dict(token_despacho=token_despacho, pendientes_despacho=(SolicitudDespacho.query.filter_by(estado='Pendiente').count() if current_user.is_authenticated and current_user.is_admin else 0))

def verificar_despacho():
    from flask import abort
    if not secrets.compare_digest(session.get('csrf_despacho', ''), request.form.get('csrf', '')) or not session.get('csrf_despacho'):
        abort(403)

def disponibles_despacho():
    ocupados = db.session.query(SolicitudDespachoPaquete.paquete_id).filter_by(activo=True)
    return Paquete.query.filter(Paquete.id_user == current_user.id, Paquete.estado == EstadoPaquete.EN_BODEGA_MIAMI, ~Paquete.id.in_(ocupados))

def notificar_despacho(s):
    asuntos = {'Pendiente':'📦 ¡Recibimos tu solicitud de despacho!', 'Aceptada':'✅ Tu solicitud de despacho fue aprobada', 'Despachada':'✈️ ¡Tus paquetes van rumbo a Colombia!', 'Cancelada':'Información sobre tu solicitud de despacho', 'Finalizada':'Tu solicitud de despacho fue finalizada'}
    try:
        html = render_template('mails/solicitud_despacho.html', s=s, asunto=asuntos[s.estado])
        ok, _ = send_email(subject=asuntos[s.estado], recipient=s.usuario.email, html_content=html)
        return ok
    except Exception:
        app.logger.exception('Error notificando despacho %s', s.id)
        return False

@app.route('/consolidar', methods=['GET','POST'])
@login_required
def consolidar_despacho():
    if request.method == 'POST':
        verificar_despacho()
        try:
            ids = sorted(set(int(x) for x in request.form.getlist('paquetes')))
            if not ids: raise ValueError('Selecciona al menos un paquete.')
            direccion = Direccion.query.filter_by(id=int(request.form.get('direccion_id','0')), id_user=current_user.id).first()
            if not direccion: raise ValueError('Selecciona una dirección válida.')
            ciudad = ''.join(c for c in unicodedata.normalize('NFD', direccion.ciudad.strip().lower()) if unicodedata.category(c) != 'Mn')
            local = ciudad in {'medellin','bello','envigado','itagui','sabaneta','la estrella','caldas','copacabana','girardota','barbosa'}
            tipo = request.form.get('tipo_entrega')
            if tipo not in ('domicilio','recoger') or (tipo == 'recoger' and not local): raise ValueError('Selecciona una modalidad válida para tu ciudad.')
            paquetes = disponibles_despacho().filter(Paquete.id.in_(ids)).order_by(Paquete.id).with_for_update().all()
            if len(paquetes) != len(ids): raise ValueError('Uno o más paquetes ya no están disponibles.')
            pesos = [float(x.peso) for x in paquetes]; valores = [float(x.precio) for x in paquetes]
            if any(not math.isfinite(x) or x <= 0 for x in pesos) or any(not math.isfinite(x) or x < 0 for x in valores): raise ValueError('Hay paquetes con peso o precio inválido. Contacta a logística.')
            resultado = calcular_importacion_estimada(sum(pesos),sum(valores),local,tipo)
            if resultado is None: raise ValueError('No fue posible consultar la TRM. Intenta nuevamente.')
            destino = dict(name=direccion.name, ciudad=direccion.ciudad, pais=direccion.pais, direccion=direccion.direccion, codigo_postal=direccion.codigo_postal, tipo=tipo)
            if request.form.get('accion') == 'confirmar':
                anterior = session.get('cotizacion_despacho')
                if anterior != [ids,destino,resultado]:
                    session['cotizacion_despacho'] = [ids,destino,resultado]
                    flash('Revisa la cotización actualizada antes de confirmar.', 'warning')
                else:
                    s = SolicitudDespacho(id_user=current_user.id,destino=destino,cotizacion=resultado)
                    for paquete in paquetes:
                        s.items.append(SolicitudDespachoPaquete(paquete_id=paquete.id,datos=dict(nombre=paquete.nombre,guia=paquete.numero_guia,peso=paquete.peso,precio=paquete.precio)))
                    db.session.add(s); db.session.commit()
                    session.pop('cotizacion_despacho',None)
                    ok = notificar_despacho(s)
                    flash('Solicitud registrada correctamente.' if ok else 'Solicitud registrada; no fue posible enviar el correo.', 'success')
                    return redirect(url_for('mis_despachos'))
            else: session['cotizacion_despacho'] = [ids,destino,resultado]
            db.session.rollback()
            return render_template('consolidar_despacho.html', paquetes=disponibles_despacho().all(), direcciones=current_user.direcciones, ids=ids, direccion_id=direccion.id, tipo=tipo, resultado=resultado)
        except (ValueError, TypeError, IntegrityError) as e:
            db.session.rollback(); flash(str(e) if isinstance(e,ValueError) else 'No fue posible registrar la solicitud. Revisa los datos o intenta nuevamente.', 'error')
    return render_template('consolidar_despacho.html', paquetes=disponibles_despacho().all(), direcciones=current_user.direcciones, ids=[], resultado=None)

@app.route('/mis_despachos')
@login_required
def mis_despachos():
    return render_template('mis_despachos.html', solicitudes=SolicitudDespacho.query.filter_by(id_user=current_user.id).order_by(SolicitudDespacho.id.desc()).all())

@app.route('/admin/solicitudes_despacho')
@admin_required
def admin_solicitudes_despacho():
    return render_template('admin_solicitudes_despacho.html', solicitudes=SolicitudDespacho.query.order_by(SolicitudDespacho.id.desc()).all())

@app.route('/admin/solicitud_despacho/<int:id>', methods=['GET','POST'])
@admin_required
def admin_detalle_despacho(id):
    s = SolicitudDespacho.query.get_or_404(id)
    if request.method == 'POST':
        verificar_despacho()
        s = SolicitudDespacho.query.filter_by(id=id).with_for_update().populate_existing().first_or_404()
        nuevo = request.form.get('estado')
        permitidos = {'Pendiente': ['Aceptada','Cancelada'], 'Aceptada':['Despachada','Cancelada'], 'Despachada':['Finalizada']}
        if nuevo not in permitidos.get(s.estado,[]):
            flash('Cambio de estado no permitido.', 'error')
        else:
            try:
                if nuevo == 'Aceptada':
                    from decimal import Decimal, InvalidOperation
                    valores = {}
                    for campo in ('servicio','impuesto_cop','envio','descuento'):
                        try:
                            v = Decimal(request.form.get(campo, ''))
                            if not v.is_finite() or v < 0 or v > 1000000000 or v != v.to_integral_value():
                                raise ValueError('Ingresa valores enteros en COP, no negativos.')
                            valores[campo] = int(v)
                        except InvalidOperation:
                            raise ValueError('Ingresa valores válidos en COP.')
                    total = valores['servicio'] + valores['impuesto_cop'] + valores['envio'] - valores['descuento']
                    if total < 0: raise ValueError('El descuento no puede superar el subtotal.')
                    nota = request.form.get('observacion','').strip()
                    if len(nota) > 1000: raise ValueError('Observación demasiado larga.')
                    # Mantener la cotización original y guardar el ajuste en el JSON existente.
                    s.cotizacion = dict(s.cotizacion, definitivo=dict(valores, total_cop=total, observacion=nota))
                if nuevo == 'Despachada':
                    ids = [i.paquete_id for i in s.items]
                    paquetes = Paquete.query.filter(Paquete.id.in_(ids)).order_by(Paquete.id).with_for_update().all()
                    if not ids or len(paquetes) != len(ids) or any(p.id_user != s.id_user or p.estado not in (EstadoPaquete.EN_BODEGA_MIAMI, EstadoPaquete.DESPACHADO_A_COLOMBIA) for p in paquetes):
                        raise ValueError('Hay paquetes con estado incompatible. Revisa el rastreo antes de despachar.')
                    for p in paquetes: p.estado = EstadoPaquete.DESPACHADO_A_COLOMBIA
                s.estado = nuevo
                if nuevo == 'Cancelada':
                    for item in s.items: item.activo = False
                db.session.commit()
            except (ValueError, IntegrityError) as e:
                db.session.rollback()
                flash(str(e) if isinstance(e, ValueError) else 'No se pudo guardar el cambio.', 'error')
                return redirect(url_for('admin_detalle_despacho',id=id))
            ok = notificar_despacho(s)
            flash('Estado actualizado.' if ok else 'Estado actualizado; correo no enviado.', 'success')
        return redirect(url_for('admin_detalle_despacho',id=id))
    return render_template('admin_detalle_despacho.html', solicitud=s)


if __name__ == "__main__":
    port = int(os.environ.get("PORT", 5000))
    app.run(host="0.0.0.0", port=port, debug=False)












