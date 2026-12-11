# GraviQwen 4: Agente local

![GraviQwen 4: Agente local](assets/graviqwen4_banner.webp)

Entorno de desarrollo agéntico multimodal **100 % local y sin coste por token**, impulsado por **`Qwen4-35B-A3B` (`UD-IQ3_XXS` + `mmproj-F16.gguf`)** sobre `llama.cpp` CUDA en Windows 11, con backend FastAPI + WebSocket y cabina visual ultraligera en React + TypeScript.

* **Portal central — Outkast Dispatch:** [https://videotutoriales.com/](https://videotutoriales.com/)
* **Vídeo 4K en YouTube (explicación paso a paso + 2 pruebas reales):** [https://youtu.be/FlAcvQ-Yep0](https://youtu.be/FlAcvQ-Yep0)
* **Noticia y resumen bilingüe en La Central:** [https://videotutoriales.com/posts/graviqwen4-agente-local.html](https://videotutoriales.com/posts/graviqwen4-agente-local.html)
* **Repositorio de demostración (clonado y levantado en el vídeo):** [0utKast/oreilly-pulse-webgpu](https://github.com/0utKast/oreilly-pulse-webgpu)

---

## Por qué existe GraviQwen 4

Trabajar con **agentes de programación** integrados en el proyecto multiplica la velocidad frente a copiar y pegar código en un chat. Hoy existen dos excusas habituales para no dar el salto:

1. **El precio de APIs y suscripciones:** gracias a modelos abiertos *Mixture of Experts* (`35B` parámetros totales, solo `~3B` activos por token) cuantizados en consumo doméstico y estrategias híbridas (modelos frontera en capa gratuita/puntual + modelo local para el trabajo diario), el coste marginal por sesión cae a **0 €**.
2. **La fantasía del «botón mágico»:** un agente local no sustituye el criterio del desarrollador. Quien espera escribir una frase vaga y marcharse obtiene aplicaciones rotas a medias; la ventaja real nace de planificar, auditar diffs, validar pruebas reales e iterar.

---

## Anatomía de la cabina visual

- **Barra superior de gobierno:**
  - Selector de proyecto activo y botón **`Abrir carpeta`** (explorador integrado sin diálogos bloqueados del sistema).
  - Indicador en vivo de **rama Git** y número de archivos modificados.
  - Conmutador de modo: **`Plan`** (solo lectura y planes Markdown) frente a **`Ejecutar`** (edición de archivos y comandos).
  - Política de cambios: **`Revisar`** (aprobación humana paso a paso) frente a **`Auto`** (aplicación directa conservando marcha atrás).
  - Estado de `llama-server ON/OFF`, botón de **avisos sonoros** (Web Audio API cuando espera aprobación o finaliza una tarea) y toggle **`Panel`** con contador de pendientes.
- **Columna izquierda (`Archivos`, `Sesiones`, `Planes`):**
  - Árbol real del proyecto con lectura directa en el visor, sesiones aisladas con modo/esfuerzo/tokens y planes arquitectónicos guardados por el agente.
- **Área central de chat multimodal:**
  - Barra de fase en tiempo real (`Procesando contexto`, `Razonando`, `Generando llamada a herramienta`, `Esperando tu aprobación`).
  - Bloques desplegables de **`Pensamiento`**, tarjetas colapsables de herramientas (`ok` / `error`), bloques de código/comandos con botón **`Copiar`** en un clic y compactación automática de contexto largo.
  - Caja de entrada con **`Ctrl+V` / arrastrar o `Adjuntar`** capturas 4K y vídeos cortos (redimensionado automático a 1280 px o casilla **`Resolución original`**), **`Auto lectura`**, selector de **`Pensamiento`** (`off`, `low`, `high`, `xhigh`) y **`Detener`**.
- **Panel derecho (`Aprobaciones y Diffs` y `Visor`):**
  - Tarjetas de comandos PowerShell con botón **`Copiar`** rápido, **`Rechazar` / `Ejecutar`** y salida completa + código de retorno.
  - Diffs unificados línea a línea (`+` verde / `-` rojo) con **`Descartar` / `Aplicar diff`** y botón **`Revertir`** para deshacer cambios aplicados en un clic.
- **Barra inferior de telemetría:**
  - Medidores reales de **VRAM**, **RAM libre**, velocidad en **tokens/s** (`prefill` + generación), ocupación exacta de la **ventana de contexto** (`Ctx / 32.768`), actividad viva de GPU (`GPU: Generando` / `GPU: Lista`), perfil `--n-cpu-moe` / `MTP` y estado **WebSocket**.

---

## Instalación paso a paso en Windows 11

### Requisitos previos
- **Windows 11** x64 con **Python 3.12+**, **`uv`**, **Node.js 20+**, **Git**, **GitHub CLI (`gh`)** y **`ffmpeg`** (solo necesario si analizas vídeos cortos; para capturas basta Pillow incluido en el backend).
- **GPU NVIDIA CUDA** recomendada (calibrado originalmente en **RTX 5070 Ti 16 GB VRAM** + 32 GB RAM; ver tabla inferior para otras tarjetas).

### 1. Clonar el repositorio e instalar dependencias del backend y frontend
```powershell
git clone https://github.com/0utKast/graviqwen4-local.git
Set-Location .\graviqwen4-local

# Dependencias del backend Python (en entorno aislado uv)
uv sync --directory .\backend

# Dependencias del frontend React + Vite
Push-Location .\frontend; npm install; Pop-Location
```

### 2. Aprovisionar `ripgrep`, `llama.cpp` CUDA y descargar `Qwen4-35B-A3B`
```powershell
.\scripts\setup_env.ps1
```
Este script automatiza:
1. Instalación de `ripgrep` (`rg`) vía `winget` si falta.
2. Descarga de `llama.cpp` (`b12977` CUDA 13.5 x64 + `cudart`) en `C:\tools\llama.cpp`.
3. Descarga paralela verificada por tamaño exacto en bytes de `unsloth/Qwen4-35B-A3B-GGUF` (`UD-IQ3_XXS`, 2 shards) y `mmproj-F16.gguf` en `C:\models\qwen4`.

*(Opcional) Crear acceso directo en el Escritorio con icono personalizado:*
```powershell
.\scripts\create_shortcut.ps1
```

### 3. Arranque en 1 clic (3 terminales independientes)
Haz doble clic en [Lanzar_Qwen4_Local.bat](Lanzar_Qwen4_Local.bat) (o en el acceso directo del Escritorio). Se abrirá **Windows Terminal** con 3 pestañas (`GraviQwen 4 LLM`, `GraviQwen 4 Backend` y `GraviQwen 4 Frontend`) y abrirá automáticamente **`http://127.0.0.1:5173`** en tu navegador.

También puedes lanzar cada servicio por separado:
```powershell
# Terminal 1: Motor llama-server (127.0.0.1:8080)
.\scripts\start_llama.ps1

# Terminal 2: Backend FastAPI + WebSocket (127.0.0.1:8000)
.\scripts\start_backend.ps1

# Terminal 3: Frontend Vite + React (127.0.0.1:5173)
.\scripts\start_frontend.ps1
```

---

## Adaptación según tu VRAM y enfoque híbrido

Puedes ajustar la descarga parcial de capas expertos MoE a CPU (`-NCpuMoe`) y el contexto (`-ContextSize`) al lanzar [`scripts/start_llama.ps1`](scripts/start_llama.ps1):

| GPU / Memoria de vídeo | Perfil recomendado | Ejemplo de comando |
| :--- | :--- | :--- |
| **16 GB VRAM** (RTX 4080 / 5070 Ti / 5080) | Perfil por defecto (`n-cpu-moe=28`, `ctx=32768`, MTP OFF) → **~63,5 tok/s** | `.\scripts\start_llama.ps1` |
| **12 GB VRAM** (RTX 3060 / 4070) | Descargar más expertos a RAM (`-NCpuMoe 34`, `-ContextSize 16384`) | `.\scripts\start_llama.ps1 -NCpuMoe 34 -ContextSize 16384` |
| **8 GB VRAM o menos / portátiles** | Reducir contexto / usar un GGUF más compacto o combinar en modo **híbrido** (plan en modelo frontera gratuito + edición en local) | `.\scripts\start_llama.ps1 -NCpuMoe 38 -ContextSize 8192` |

> **Nota de rendimiento (`MTP OFF` vs `ON`):** En las pruebas empíricas ([`benchmarks/FASE0_RESULTADOS.md`](benchmarks/FASE0_RESULTADOS.md)) bajo descarga parcial MoE (`--n-cpu-moe 28`), mantener `MTP OFF` alcanzó **`63,51 tok/s`** de generación y **`579,16 tok/s`** de prefill frente a `58,86 tok/s` con `MTP ON`, ahorrando además `~1,2 GB` de VRAM y `> 1,2 GB` de RAM. Se puede activar opcionalmente con `-EnableMtp`.

---

## Verificación y pruebas automáticas

```powershell
# Suite de pruebas unitarias e integración del backend (sin necesidad de GPU activa)
uv run --directory .\backend pytest -v

# Prueba E2E real: arranca su propio llama-server en el puerto 8089
# (requiere llama.cpp, los GGUF y `pytest` en el Python del sistema; si falta, la prueba se omite)
$env:RUN_LIVE_QWEN4 = "1"; uv run --directory .\backend pytest .\tests\test_e2e_live_qwen4.py -v -s

# Comprobación TypeScript y compilación de producción del frontend
Push-Location .\frontend; npx tsc --noEmit; if ($LASTEXITCODE -eq 0) { npm run build }; Pop-Location
```

---

## Estructura principal

```text
├── assets/                   # Icono .ico y portada WebP
├── backend/                  # API FastAPI, loop agéntico, herramientas, SQLite y 17 tests
├── benchmarks/               # Resultados calibrados de Fase 0 y métricas JSON
├── config/                   # Perfil llama_profile.json
├── frontend/                 # Interfaz React 18 + Vite + TypeScript (cabina visual)
├── scripts/                  # Aprovisionamiento CUDA/GGUF, lanzadores y acceso directo
├── Lanzar_Qwen4_Local.bat    # Arranque en 1 clic (Windows Terminal + navegador)
└── LICENSE                   # Licencia MIT
```

## Licencia

Distribuido bajo licencia **MIT** ([LICENSE](LICENSE)). Si construyes herramientas o flujos encima, recuerda enlazar al repositorio y al portal central [Outkast Dispatch](https://videotutoriales.com/).
