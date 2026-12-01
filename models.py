from extencions import db
from sqlalchemy import Column, Integer, String, Boolean, Float, ForeignKey, Enum, Date, Text
# la clomuna de arriba solo hace que s epueda tranajar con clomun, etc sin mensionar db. al principio
from sqlalchemy.orm import relationship
from flask_login import UserMixin
import enum

class EstadoPaquete(enum.Enum):
    COMPRADO = "Comprado en Tienda"
    DESPACHADO_TIENDA = "Despachado por Tienda"
    DESPACHADO_A_COLOMBIA = "Despachado Bodega Miami"
    EN_BODEGA_MIAMI = "Llegó a Bodega Miami"
    EN_AEROPUERTO = "Llegó Aeropuerto Bogotá"
    EN_ADUANA_BOGOTA = "En Aduana Bogotá"
    EN_COLOMBIA = "En Bodega Medellín"
    LLEGO = "Despachado a tú Dirección"
    ENTREGADO = "Entregado"

class Paquete(db.Model):
    __tablename__ = 'paquetes'

    id = Column(Integer, primary_key=True, autoincrement=True)
    id_user = Column(Integer, ForeignKey('users.id'), nullable=False)
    nombre = Column(String(100), nullable=False)
    precio = Column(String(50), nullable=False)
    numero_guia = Column(String(100), unique=True, nullable=False)
    peso = Column(String(50), nullable=False)
    estado = Column(Enum(EstadoPaquete),
                    default=EstadoPaquete.DESPACHADO_A_COLOMBIA,
                    nullable=False)
    prealerta = Column(Boolean, default=False, nullable=False)
    fecha_recibido = Column(Date, nullable=True)

    usuario = relationship('User', back_populates='paquetes')

    def __repr__(self):
        return f"<Paquete(nombre='{self.nombre}', estado='{self.estado.name}', usuario_id={self.id_user})>"
class FotoPaquete(db.Model):
    __tablename__ = "foto_paquetes"

    id = Column(Integer, primary_key=True, autoincrement=True)
    paquete_id = Column(Integer, ForeignKey("paquetes.id"), nullable=False)
    url = Column(Text, nullable=False)
    principal = Column(Boolean, default=False)

    paquete = relationship("Paquete", backref="fotos")

    def __repr__(self):
        return f"<FotoPaquete(paquete_id={self.paquete_id})>"


class User(db.Model, UserMixin):
    __tablename__ = 'users'

    id = Column(Integer, primary_key=True, autoincrement=True)
    is_admin = Column(Boolean, default=False)
    user_first_name = Column(String(100), nullable=False)
    user_last_name = Column(String(100), nullable=False)
    email = Column(String(255), nullable=False, unique=True)
    number = Column(String(20), nullable=False, unique=True)
    password = Column(String(255), nullable=False)

    paquetes = relationship('Paquete', cascade="all, delete-orphan", back_populates='usuario', lazy=True)
    direcciones = relationship('Direccion', cascade="all, delete-orphan", back_populates='usuario', lazy=True)


    def __repr__(self):
        return f"<Usuario(user_name='{self.user_first_name}', email='{self.email}')>"
    
class Direccion(db.Model):
    __tablename__ = 'direcciones'

    id = Column(Integer, primary_key=True, autoincrement=True)  # ID único de la dirección
    id_user = Column(Integer, ForeignKey('users.id'), nullable=False)  # Relación con usuario

    pais = Column(String(100), nullable=False)
    ciudad = Column(String(100), nullable=False)
    direccion = Column(String(200), nullable=False)
    codigo_postal = Column(String(20), nullable=True)
    name = Column(String(100), nullable=False, default='')
    # Relación reversa para acceder desde el usuario
    usuario = relationship('User', back_populates='direcciones')


class Producto(db.Model):
    __tablename__ = 'productos'

    id = db.Column(db.Integer, primary_key=True)
    nombre = db.Column(db.Text, nullable=False)
    precio = db.Column(db.String(50), nullable=False)
    peso = db.Column(db.String(50), nullable=False)
    imagen = db.Column(db.Text)  # ruta de imagen
    categoria = db.Column(db.Text, nullable=False)
    
    def __repr__(self):

        return f'<Producto {self.nombre}>'








class SolicitudDespacho(db.Model):
    __tablename__ = 'solicitudes_despacho'
    id = Column(Integer, primary_key=True)
    id_user = Column(Integer, ForeignKey('users.id'), nullable=False, index=True)
    fecha = Column(db.DateTime, nullable=False, server_default=db.func.now())
    estado = Column(String(30), nullable=False, default='Pendiente')
    destino = Column(db.JSON, nullable=False)
    cotizacion = Column(db.JSON, nullable=False)
    usuario = relationship('User')
    items = relationship('SolicitudDespachoPaquete', back_populates='solicitud', cascade='all, delete-orphan')

class SolicitudDespachoPaquete(db.Model):
    __tablename__ = 'solicitudes_despacho_paquetes'
    id = Column(Integer, primary_key=True)
    solicitud_id = Column(Integer, ForeignKey('solicitudes_despacho.id'), nullable=False)
    paquete_id = Column(Integer, ForeignKey('paquetes.id'), nullable=False, index=True)
    datos = Column(db.JSON, nullable=False)
    activo = Column(Boolean, nullable=False, default=True)
    solicitud = relationship('SolicitudDespacho', back_populates='items')
    __table_args__ = (db.Index('uq_despacho_paquete_activo', 'paquete_id', unique=True, postgresql_where=db.text('activo IS TRUE')),)
