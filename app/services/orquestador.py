import json

from pydantic import ValidationError

from app.schemas.chat import ChatSalida, HerramientaUsada
from app.schemas.prestamo import PrestamoEntrada
from app.services.modelo import predecir

NOMBRE_TOOL = "calcular_riesgo_impago"
MAX_VUELTAS = 4

SISTEMA = (
    "Eres un asistente de riesgo de un banco. Cuando tengas todos los datos de una solicitud de "
    "prestamo, llama a la herramienta calcular_riesgo_impago. Si falta algun dato, pidelo. "
    "Nunca inventes valores. Responde en espanol y de forma breve."
)


def leer_argumentos(texto):
    """YA HECHO: convierte el texto JSON de la tool en dict ({} si no es JSON valido)."""
    try:
        datos = json.loads(texto)
    except (json.JSONDecodeError, TypeError):
        return {}
    if isinstance(datos, dict):
        return datos
    return {}


def definir_tool():
    """Definicion de la tool en formato OpenAI. Los parametros salen de PrestamoEntrada."""
    return {
        "type": "function",
        "function": {
            "name": NOMBRE_TOOL,
            "description": "Calcula la probabilidad de impago de una solicitud de prestamo "
            "y devuelve la decision (aprobar, revisar o rechazar).",
            "parameters": PrestamoEntrada.model_json_schema(),
        },
    }


def ejecutar_tool(nombre, argumentos_json):
    """Ejecuta la tool. Nunca lanza excepciones: devuelve siempre un dict con "ok"."""
    if nombre != NOMBRE_TOOL:
        return {"ok": False, "error": f"Herramienta desconocida: {nombre}"}
    argumentos = leer_argumentos(argumentos_json)
    if not argumentos:
        return {"ok": False, "error": "Los argumentos no son un JSON valido"}
    try:
        entrada = PrestamoEntrada(**argumentos)
    except ValidationError as error:
        detalles = []
        for e in error.errors():
            campo = ".".join(str(x) for x in e["loc"]) or "entrada"
            detalles.append(f"{campo}: {e['msg']}")
        return {"ok": False, "error": "Datos invalidos -> " + "; ".join(detalles)}
    salida = predecir(entrada)
    return {"ok": True, **salida.model_dump()}


def responder(mensajes, llm):
    """Bucle LLM -> tool -> LLM. Como mucho MAX_VUELTAS llamadas al LLM."""
    historial = [{"role": "system", "content": SISTEMA}]
    for m in mensajes:
        historial.append({"role": m.role, "content": m.content})

    herramientas = [definir_tool()]
    herramienta_usada = None

    for _ in range(MAX_VUELTAS):
        respuesta = llm.completar(historial, herramientas)
        llamadas = respuesta.get("tool_calls") or []
        if not llamadas:
            return ChatSalida(respuesta=respuesta.get("content") or "", herramienta=herramienta_usada)

        historial.append(
            {"role": "assistant", "content": respuesta.get("content"), "tool_calls": llamadas}
        )
        for llamada in llamadas:
            nombre = llamada["function"]["name"]
            argumentos_json = llamada["function"]["arguments"]
            resultado = ejecutar_tool(nombre, argumentos_json)
            herramienta_usada = HerramientaUsada(
                nombre=nombre, argumentos=leer_argumentos(argumentos_json), resultado=resultado
            )
            historial.append(
                {"role": "tool", "tool_call_id": llamada["id"], "content": json.dumps(resultado)}
            )

    return ChatSalida(
        respuesta="No he podido completar el calculo tras varios intentos. "
        "Revisa los datos de la solicitud e intentalo de nuevo.",
        herramienta=herramienta_usada,
    )
