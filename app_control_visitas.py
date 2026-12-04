#!/usr/bin/env python
# coding: utf-8

import os
import math
import re
import io
import pandas as pd
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo
from PIL import Image, ImageOps
import streamlit as st
from streamlit_js_eval import get_geolocation

# --- NUEVAS LIBRERÍAS PARA GOOGLE SHEETS ---
import gspread
from google.oauth2.service_account import Credentials

# -----------------------------------------------------------------------------
# 1. CONFIGURACIÓN DE LA INTERFAZ MÓVIL Y ESTILOS
# -----------------------------------------------------------------------------
st.set_page_config(page_title="Control de Visitas GeoLab", page_icon="📍", layout="centered")

CARPETA_FOTOS = "Fotos_Evidencia"
ID_HOJA_GOOGLE = "1g_s2Er8BAYDDJ09Rpbq_Mbssv_K9mXROLBHxfC5eQck"

if not os.path.exists(CARPETA_FOTOS):
    os.makedirs(CARPETA_FOTOS)

if 'cam_key_id' not in st.session_state:
    st.session_state['cam_key_id'] = 0

# -----------------------------------------------------------------------------
# CONEXIÓN A GOOGLE SHEETS
# -----------------------------------------------------------------------------
@st.cache_resource
def get_gsheets_client():
    """Crea y cachea el cliente de Google Sheets usando los secretos."""
    creds = Credentials.from_service_account_info(
        st.secrets["connections"]["gsheets"],
        scopes=["https://www.googleapis.com/auth/spreadsheets"]
    )
    return gspread.authorize(creds)

# -----------------------------------------------------------------------------
# SIDEBAR
# -----------------------------------------------------------------------------
st.sidebar.title("📌 Menú GeoLab")
modo_app = st.sidebar.radio("Selecciona el perfil:", [
    "📱 Registro de Visitas (Vendedor)", 
    "🔐 Panel Admin / Auditoría"
])

st.sidebar.divider()

if st.sidebar.button("🔄 Recargar Datos de la Nube", use_container_width=True):
    st.cache_data.clear()
    if 'foto_comprimida_bytes' in st.session_state:
        del st.session_state['foto_comprimida_bytes']
    st.session_state['cam_key_id'] += 1
    st.sidebar.success("¡Caché borrada! Leyendo la versión más reciente de Google Sheets...")
    st.rerun()

# -----------------------------------------------------------------------------
# 2. FUNCIONES DE APOYO, ZONA HORARIA Y OPTIMIZACIÓN
# -----------------------------------------------------------------------------
def obtener_fecha_hora_actual():
    try:
        ahora_caracas = datetime.now(ZoneInfo("America/Caracas"))
    except Exception:
        ahora_caracas = datetime.utcnow() - timedelta(hours=4)
    return ahora_caracas.strftime("%Y-%m-%d %H:%M:%S")

def calcular_distancia_haversine(lat1, lon1, lat2, lon2):
    R = 6371000
    phi1, phi2 = math.radians(lat1), math.radians(lat2)
    delta_phi = math.radians(lat2 - lat1)
    delta_lambda = math.radians(lon2 - lon1)
    a = (math.sin(delta_phi / 2) ** 2 +
         math.cos(phi1) * math.cos(phi2) * math.sin(delta_lambda / 2) ** 2)
    c = 2 * math.atan2(math.sqrt(a), math.sqrt(1 - a))
    return round(R * c, 2)

def limpiar_formato_rif(rif_raw):
    if not rif_raw:
        return ""
    return re.sub(r'[^A-Za-z0-9]', '', str(rif_raw)).upper()

def comprimir_y_procesar_foto(bytes_imagen, max_dimension=1280, calidad=75):
    if not bytes_imagen:
        return None
    try:
        imagen = Image.open(io.BytesIO(bytes_imagen))
        imagen = ImageOps.exif_transpose(imagen)
        if imagen.mode in ("RGBA", "P"):
            imagen = imagen.convert("RGB")
        imagen.thumbnail((max_dimension, max_dimension), Image.Resampling.LANCZOS)
        buffer_salida = io.BytesIO()
        imagen.save(buffer_salida, format="JPEG", optimize=True, quality=calidad)
        return buffer_salida.getvalue()
    except Exception as e:
        st.error(f"Error comprimiendo foto: {e}")
        return None

def guardar_foto_disco(bytes_comprimidos, comercio_nombre):
    # NOTA: Esto sigue guardando localmente. Se perderá si Streamlit Cloud se reinicia.
    if not bytes_comprimidos:
        return ""
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    nombre_limpio = re.sub(r'[^A-Za-z0-9]', '_', str(comercio_nombre))
    nombre_archivo = f"{timestamp}_{nombre_limpio}.jpg"
    ruta_completa = os.path.join(CARPETA_FOTOS, nombre_archivo)
    with open(ruta_completa, "wb") as f:
        f.write(bytes_comprimidos)
    return ruta_completa

@st.cache_data
def cargar_prospectos():
    ruta_excel = "Prospectos_Asignados_y_Desbordamiento.xlsx"
    if not os.path.exists(ruta_excel):
        ruta_excel = r"D:\Usuarios\jmontesdeoca\Desktop\GeoLab\Exp2\Asignaciones\Prospectos_Asignados_y_Desbordamiento.xlsx"
    df = pd.read_excel(ruta_excel, sheet_name="Prospectos_Asignados")
    df.columns = df.columns.str.strip()
    return df

# --- FUNCIONES DE LECTURA DESDE GOOGLE SHEETS ---
@st.cache_data(ttl=60)
def obtener_comercios_finalizados():
    try:
        client = get_gsheets_client()
        sheet = client.open_by_key(ID_HOJA_GOOGLE).sheet1
        data = sheet.get_all_records()
        if not data:
            return []
        
        df_aud = pd.DataFrame(data)
        if 'Comercio' in df_aud.columns and 'Estatus' in df_aud.columns:
            estatus_reintento = ["Cerrado temporalmente", "No desea ser visitado", "Cerrado", "No interesado"]
            definitivos = df_aud[~df_aud['Estatus'].isin(estatus_reintento)]['Comercio'].unique().tolist()
            df_reintentos = df_aud[df_aud['Estatus'].isin(estatus_reintento)]
            conteo_reintentos = df_reintentos.groupby('Comercio').size()
            descartados_segunda_visita = conteo_reintentos[conteo_reintentos >= 2].index.tolist()
            return list(set(definitivos + descartados_segunda_visita))
    except Exception as e:
        print(f"Error leyendo finalizados de GSheets: {e}")
        return []
    return []

@st.cache_data(ttl=60)
def obtener_conteo_visitas_comercio(comercio_nombre):
    try:
        client = get_gsheets_client()
        sheet = client.open_by_key(ID_HOJA_GOOGLE).sheet1
        data = sheet.get_all_records()
        if not data:
            return 0
        df_aud = pd.DataFrame(data)
        if 'Comercio' in df_aud.columns:
            return len(df_aud[df_aud['Comercio'] == comercio_nombre])
    except Exception as e:
        print(f"Error leyendo conteo de GSheets: {e}")
    return 0


# =============================================================================
# MODO 1: REGISTRO DE VISITAS DE CAMPO (ASESORES DE VENTA)
# =============================================================================
if modo_app == "📱 Registro de Visitas (Vendedor)":
    st.title("📍 Control de Visitas de Campo")
    st.subheader("Validación Geofencing y Navegación")

    try:
        df_prospectos = cargar_prospectos()
    except Exception:
        st.error("❌ No se encontró el archivo 'Prospectos_Asignados_y_Desbordamiento.xlsx' en el servidor.")
        st.stop()

    columnas_lower = {col.lower(): col for col in df_prospectos.columns}
    
    col_sucursal  = columnas_lower.get('sucursal', df_prospectos.columns[0])
    col_estado    = columnas_lower.get('estado', None)
    col_municipio = columnas_lower.get('municipio', None)
    col_parroquia = columnas_lower.get('parroquia', None)

    def normalizar_texto(valor):
        if pd.isna(valor):
            return valor
        return str(valor).strip().title()

    cols_geograficas = [col_sucursal, col_estado, col_municipio, col_parroquia]
    for col in cols_geograficas:
        if col and col in df_prospectos.columns:
            df_prospectos[col] = df_prospectos[col].apply(normalizar_texto)

    # --- INICIO DEL FILTRO EN CASCADA ---
    sucursales_disponibles = sorted(df_prospectos[col_sucursal].dropna().unique())
    sucursal_sel = st.selectbox("🏢 1. Selecciona tu Sucursal:", sucursales_disponibles)
    
    df_actual = df_prospectos[df_prospectos[col_sucursal] == sucursal_sel].copy()

    estado_sel = ""
    if col_estado and col_estado in df_actual.columns:
        estados_disponibles = sorted(df_actual[col_estado].dropna().unique())
        if estados_disponibles:
            estado_sel = st.selectbox("🗺️ 2. Selecciona tu Estado:", estados_disponibles)
            df_actual = df_actual[df_actual[col_estado] == estado_sel].copy()

    municipio_sel = ""
    if col_municipio and col_municipio in df_actual.columns:
        municipios_disponibles = sorted(df_actual[col_municipio].dropna().unique())
        if municipios_disponibles:
            municipio_sel = st.selectbox("🏙️ 3. Selecciona tu Municipio:", municipios_disponibles)
            df_actual = df_actual[df_actual[col_municipio] == municipio_sel].copy()

    parroquia_sel = ""
    if col_parroquia and col_parroquia in df_actual.columns:
        parroquias_disponibles = sorted(df_actual[col_parroquia].dropna().unique())
        if parroquias_disponibles:
            parroquia_sel = st.selectbox("🏘️ 4. Selecciona tu Parroquia:", parroquias_disponibles)
            df_actual = df_actual[df_actual[col_parroquia] == parroquia_sel].copy()

    col_asesor = columnas_lower.get('id-nombre', columnas_lower.get('id_vendedor', 'Asesor'))
    vendedores_disponibles = sorted(df_actual[col_asesor].dropna().astype(str).unique())

    if len(vendedores_disponibles) == 0:
        st.warning("⚠️ No hay asesores disponibles para la zona seleccionada.")
        st.stop()

    vendedor_sel = st.selectbox("👤 5. Selecciona tu Asesor (ID - Nombre):", vendedores_disponibles)
    df_vendedor_total = df_actual[df_actual[col_asesor].astype(str) == vendedor_sel].copy()
    # --- FIN DEL FILTRO EN CASCADA ---

    completados_lista = obtener_comercios_finalizados()
    col_nombre = columnas_lower.get('nombre', 'Nombre')
    df_vendedor_pendiente = df_vendedor_total[~df_vendedor_total[col_nombre].isin(completados_lista)].copy()

    total_asignados = len(df_vendedor_total)
    restantes = len(df_vendedor_pendiente)
    atendidos = total_asignados - restantes

    st.info(f"📋 **Progreso de Cartera:** Quedan **{restantes}** pendientes de {total_asignados} asignados ({atendidos} cerrados/finalizados).")

    if restantes == 0:
        st.balloons()
        st.success("🎉 **¡Felicidades!** Has completado la visita de todos tus prospectos asignados.")
    else:
        col_lat = columnas_lower.get('latitud', columnas_lower.get('lat', 'Latitud'))
        col_lon = columnas_lower.get('longitud', columnas_lower.get('lon', 'Longitud'))

        prospecto_sel_nombre = st.selectbox("🏪 Selecciona el comercio a visitar:", df_vendedor_pendiente[col_nombre].values)
        row_prospecto = df_vendedor_pendiente[df_vendedor_pendiente[col_nombre] == prospecto_sel_nombre].iloc[0]

        lat_target = float(str(row_prospecto[col_lat]).replace(',', '.'))
        lon_target = float(str(row_prospecto[col_lon]).replace(',', '.'))

        num_intentos_previos = obtener_conteo_visitas_comercio(prospecto_sel_nombre)
        if num_intentos_previos == 1:
            st.warning("⚠️ **ATENCIÓN:** Este comercio se encuentra en **SEGUNDO INTENTO DE VISITA**.")

        st.markdown("### 🏬 Detalles del Comercio")
        with st.container():
            col_a, col_b = st.columns(2)
            rubro_val = str(row_prospecto.get('Rubro', row_prospecto.get('rubro', 'No especificado')))
            tel_val = str(row_prospecto.get('Telefono', row_prospecto.get('telefono', row_prospecto.get('phone', 'No disponible'))))
            web_val = str(row_prospecto.get('Sitio_Web', row_prospecto.get('website', row_prospecto.get('sitio_web', 'No disponible'))))

            col_a.markdown(f"**🏷 Rubro:** {rubro_val}")
            col_a.markdown(f"**📞 Teléfono Principal:** {tel_val}")
            col_b.markdown(f"**🌐 Sitio Web:** {web_val}")
            col_b.markdown(f"**📍 Coordenadas:** `{lat_target}, {lon_target}`")

        url_gmaps_navegacion = f"https://www.google.com/maps/dir/?api=1&destination={lat_target},{lon_target}"
        st.link_button("🗺 IR (Abrir Ruta en Google Maps)", url_gmaps_navegacion, use_container_width=True)

        st.divider()
        st.subheader("🛰️ Validación de Coordenada GPS")

        loc = get_geolocation()

        if loc:
            lat_vendedor = loc['coords']['latitude']
            lon_vendedor = loc['coords']['longitude']

            st.success(f"📍 GPS Capturado: `{lat_vendedor:.5f}, {lon_vendedor:.5f}`")

            distancia_m = calcular_distancia_haversine(lat_vendedor, lon_vendedor, lat_target, lon_target)
            RADIO_MAXIMO_M = 40.0

            st.metric(label="Distancia al Establecimiento", value=f"{distancia_m} metros")

            if distancia_m <= RADIO_MAXIMO_M:
                st.success("✅ **CHECK-IN HABILITADO:** Confirmado que estás presencialmente en el comercio.")

                st.markdown("### 📝 Formulario de Registro")

                estatus_visita = st.selectbox("Estatus de la Visita (*):", [
                    "Efectiva / Visita realizada", 
                    "Cliente Existente",
                    "Cerrado",
                    "Clausurado",
                    "No interesado", 
                    "Local no existe / Cambió de rubro"
                ], key="w_estatus_visita")

                codigo_cliente_input = ""
                if estatus_visita == "Cliente Existente":
                    codigo_cliente_input = st.text_input("🆔 Código del Cliente (* Obligatorio):", placeholder="Ej: 001234", key="w_codigo_cliente").strip()

                st.markdown("#### 📸 Captura de Evidencia Fotográfica (En Vivo)")
                
                cam_key = f"cam_widget_{st.session_state['cam_key_id']}"
                foto_camara = st.camera_input("Tomar foto del local en tiempo real", key=cam_key)

                if foto_camara is not None:
                    bytes_raw = foto_camara.getvalue()
                    st.session_state['foto_comprimida_bytes'] = comprimir_y_procesar_foto(bytes_raw)

                if st.session_state.get('foto_comprimida_bytes') is not None:
                    st.success("📸 **Foto procesada y asegurada en el sistema.**")
                    st.image(st.session_state['foto_comprimida_bytes'], caption="Vista previa comprimida (~150 KB)", width=250)

                rif_cliente_input = st.text_input("📄 Número de RIF del Cliente (Sin guiones, Ej: J123456780) (* Obligatorio para visitas efectivas):", key="w_rif_cliente")
                telefono_add = st.text_input("📞 Teléfono Adicional / Contacto Secundario:", key="w_telefono_add")

                st.markdown("---")
                st.markdown("#### 📊 Encuesta de Mercado (Opcional)")

                trabaja_bebidas_alimentos = st.radio("¿Vende o trabaja Ud. con Bebidas y Alimentos?", ["Sin responder", "SI", "NO"], horizontal=True, key="w_trabaja_bebidas")
                trabaja_embutidos = st.radio("¿Vende o trabaja Ud. con embutidos?", ["Sin responder", "SI", "NO"], horizontal=True, key="w_trabaja_embutidos")
                cuales_embutidos = st.text_input("¿Cuáles embutidos trabaja? (Opcional):", key="w_cuales_embutidos")
                posee_nevera = st.radio("¿Posee Nevera / Exhibidor Refrigerado?", ["Sin responder", "SI", "NO"], horizontal=True, key="w_posee_nevera")
                posee_rebanadora = st.radio("¿Posee rebanadora?", ["Sin responder", "SI", "NO"], horizontal=True, key="w_posee_rebanadora")
                observaciones = st.text_area("Observaciones de la visita:", key="w_observaciones")

                if st.button("📌 Registrar Visita y Guardar Check-in", type="primary", use_container_width=True):

                    if estatus_visita == "CLIENTE EXISTENTE" and not codigo_cliente_input:
                        st.error("❌ **CAMPO OBLIGATORIO:** Debes ingresar el Código del Cliente para registrar esta visita.")
                        st.stop()

                    rif_limpio = limpiar_formato_rif(rif_cliente_input)
                    if estatus_visita == "Efectiva / Visita realizada":
                        if not rif_limpio:
                            st.error("❌ **CAMPO OBLIGATORIO:** Debes ingresar el RIF del cliente para registrar una visita Efectiva.")
                            st.stop()
                        elif len(rif_limpio) < 7:
                            st.error("❌ **FORMATO INVÁLIDO:** Por favor ingresa un RIF válido sin guiones (Ejemplo: J123456780).")
                            st.stop()

                    bytes_foto_final = st.session_state.get('foto_comprimida_bytes', None)

                    if estatus_visita in ["Local no existe / Cambió de rubro", "Clausurado", "Efectiva / Visita realizada", "CLIENTE EXISTENTE"] and bytes_foto_final is None:
                        st.error("❌ **FOTO REQUERIDA:** Debes tomar la foto con la cámara antes de guardar.")
                        st.stop()

                    ruta_foto_guardada = ""
                    if bytes_foto_final is not None:
                        ruta_foto_guardada = guardar_foto_disco(bytes_foto_final, prospecto_sel_nombre)

                    fecha_hora_caracas = obtener_fecha_hora_actual()

                    # =========================================================
                    # GUARDADO EN GOOGLE SHEETS
                    # =========================================================
                    fila = [
                        fecha_hora_caracas, sucursal_sel, estado_sel, municipio_sel,
                        parroquia_sel, vendedor_sel, prospecto_sel_nombre, estatus_visita,
                        codigo_cliente_input, num_intentos_previos + 1, rif_limpio,
                        telefono_add, trabaja_bebidas_alimentos, trabaja_embutidos,
                        cuales_embutidos, posee_nevera, posee_rebanadora, distancia_m,
                        lat_vendedor, lon_vendedor, ruta_foto_guardada, observaciones
                    ]

                    try:
                        client = get_gsheets_client()
                        sheet = client.open_by_key(ID_HOJA_GOOGLE).sheet1
                        
                        # Si la hoja está vacía, escribe primero los encabezados
                        if not sheet.get_all_values():
                            encabezados = [
                                'Fecha_Hora', 'Sucursal', 'Estado', 'Municipio', 'Parroquia',
                                'Asesor', 'Comercio', 'Estatus', 'Codigo_Cliente', 'Intento_Numero',
                                'RIF_Cliente', 'Telefono_Adicional', 'Trabaja_Bebidas_Alimentos',
                                'Trabaja_Embutidos', 'Cuales_Embutidos', 'Posee_Nevera',
                                'Posee_Rebanadora', 'Distancia_Metros', 'Lat_GPS_Vendedor',
                                'Lon_GPS_Vendedor', 'Ruta_Foto_Evidencia', 'Observaciones'
                            ]
                            sheet.append_row(encabezados)
                        
                        sheet.append_row(fila)
                    except Exception as e:
                        st.error(f"❌ **Error de conexión:** No se pudo guardar en Google Sheets. Detalles: {e}")
                        st.stop()

                    # Limpiar el formulario tras guardar
                    if 'foto_comprimida_bytes' in st.session_state:
                        del st.session_state['foto_comprimida_bytes']
                    
                    llaves_a_borrar = [
                        "w_estatus_visita", "w_codigo_cliente", "w_rif_cliente", 
                        "w_telefono_add", "w_trabaja_bebidas", "w_trabaja_embutidos", 
                        "w_cuales_embutidos", "w_posee_nevera", "w_posee_rebanadora", 
                        "w_observaciones"
                    ]
                    for llave in llaves_a_borrar:
                        if llave in st.session_state:
                            del st.session_state[llave]

                    st.session_state['cam_key_id'] += 1
                    st.cache_data.clear()
                    st.balloons()

                    if estatus_visita in ["Cerrado", "No interesado"] and num_intentos_previos == 0:
                        st.warning("⚠️ **Visita Registrada (1er Intento):** El prospecto se mantendrá en tu lista para una segunda visita de verificación.")
                    else:
                        st.success("🎉 **¡Visita Auditada con Éxito!** Registro guardado en la nube. Lista actualizada.")

                    st.rerun()
            else:
                st.error(f"🚫 **CHECK-IN BLOQUEADO:** Te encuentras a {distancia_m} metros. Acércate a menos de {RADIO_MAXIMO_M} metros para habilitar el registro.")
        else:
            st.warning("⚠️ Oprime **Permitir** en la ventana flotante de tu navegador móvil para activar la lectura del GPS.")

# =============================================================================
# MODO 2: PANEL DE ADMINISTRACIÓN Y AUDITORÍA (COORDINACIÓN)
# =============================================================================
elif modo_app == "🔐 Panel Admin / Auditoría":
    st.title("🔐 Panel de Control de Auditoría")

    password = st.text_input("Ingresa la clave de administrador:", type="password")

    if password == "Geolab2026":
        st.success("🔓 Acceso concedido")

        try:
            client = get_gsheets_client()
            sheet = client.open_by_key(ID_HOJA_GOOGLE).sheet1
            data = sheet.get_all_records()
            
            if len(data) > 0:
                df_auditoria = pd.DataFrame(data)

                st.subheader("📊 Resumen General de Visitas")
                col1, col2, col3 = st.columns(3)
                col1.metric("Total Visitas Auditadas", len(df_auditoria))

                col_asesor_aud = 'Asesor' if 'Asesor' in df_auditoria.columns else 'id_vendedor'
                col2_val = df_auditoria[col_asesor_aud].nunique() if col_asesor_aud in df_auditoria.columns else 0
                col2.metric("Asesores Activos", col2_val)

                col3.metric("Visitas Efectivas", len(df_auditoria[df_auditoria['Estatus'].str.contains("Efectiva", na=False)]))

                st.subheader("📋 Registro Detallado de Check-ins y Encuesta")
                st.dataframe(df_auditoria, use_container_width=True)

                st.subheader("🖼️ Visor de Evidencias Fotográficas")
                df_con_fotos = df_auditoria[df_auditoria['Ruta_Foto_Evidencia'].notna() & (df_auditoria['Ruta_Foto_Evidencia'] != "")]

                if len(df_con_fotos) > 0:
                    comercio_foto_sel = st.selectbox("Selecciona un comercio para ver su foto de evidencia:", df_con_fotos['Comercio'].unique())
                    registro_foto = df_con_fotos[df_con_fotos['Comercio'] == comercio_foto_sel].iloc[-1]

                    ruta_img = registro_foto['Ruta_Foto_Evidencia']
                    if os.path.exists(ruta_img):
                        st.image(ruta_img, caption=f"Foto evidencia de {comercio_foto_sel} - Estatus: {registro_foto['Estatus']}")
                    else:
                        st.warning("La foto registrada se perdió porque el servidor se reinició, pero los datos de texto están a salvo en Google Sheets.")
                else:
                    st.info("No hay fotos de evidencia guardadas aún.")

                csv_data = df_auditoria.to_csv(index=False, encoding='utf-8-sig').encode('utf-8-sig')

                st.download_button(
                    label="📥 Descargar Reporte Completo de Visitas (CSV / Excel)",
                    data=csv_data,
                    file_name=f"Reporte_Auditoria_Visitas_{datetime.now().strftime('%Y%m%d')}.csv",
                    mime="text/csv",
                    use_container_width=True
                )
            else:
                st.info("ℹ️ Aún no hay registros de visitas capturados en Google Sheets. ¡Realiza tu primera visita!")
                
        except Exception as e:
            st.error(f"❌ Error de conexión al panel de administración: {e}")
            st.info("Verifica que tu archivo secrets.toml esté bien configurado.")
            
    elif password != "":
        st.error("🔑 Clave de acceso incorrecta.")
