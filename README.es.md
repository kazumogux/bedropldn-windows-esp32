# bedropldn-windows-esp32

[English](README.md) | [日本語](README.ja.md) | Español | [Português](README.pt.md)

![Hosting](docs/screenshot-es.png)

![Guide](docs/screenshot-es-guide.png)

Un host LDN de bedROP para Windows + ESP32-S3 / ESP32-S2 Mini.

Sustituye la configuración de bedROPldn basada en Linux + un adaptador
Wi-Fi capaz de inyección por un ESP32-S3 o un ESP32-S2 Mini
(LOLIN S2 Mini; punto de acceso LDN + retransmisión UDP) y una
aplicación de Windows (gestión de BDS + retransmisión + GUI), de modo
que bedROP puede entregarse a una Switch 2 (Minecraft v26.62) sin una
Switch 1 modificada como host.

## Estado actual

Están implementados la CLI/GUI del host de Windows, el firmware del
ESP32, la capa de sesión LDN del lado del host y el manejo del
material secreto. En hardware real (un modelo multilingüe con FW
23.6.0 que ya había estado en línea, Minecraft 26.62), el proceso
completo está verificado: iniciar el alojamiento -> aparece el mundo
-> unirse -> descarga del paquete de 7,4 MB -> instalación completada.

Además, una ejecución completa en una consola objetivo fue verificada
por Alberto Antonio Mariscal (FW 23.0.1, Minecraft 26.62, un amigo en
caché, ESP32-S2 Mini): 12/12 uniones correctas, y la persistencia +
kaiHEN + hbmenu confirmados. Las propias consolas del autor no pueden
probar la ejecución completa (las unidades con FW 23.0.1 o inferior no
tienen ningún amigo en caché; las unidades con un amigo en caché están
en FW 23.6.0, fuera del alcance). El envío de la persistencia sin
conexión mediante el ESP32 aún no está verificado en hardware real.

Notas de las pruebas en hardware real: la consola en la que funcionó
era un modelo multilingüe. Con el idioma de visualización de Minecraft
en japonés, el paquete Payload runner no se carga después de la
instalación ("Failed to load resource pack"); con el idioma de
visualización en inglés sí se carga. En un modelo multilingüe, cambia
el idioma de visualización a inglés. Para usar un modelo japonés
doméstico (visualización en japonés), sigue el procedimiento de
texts del capítulo 2 de la guía en japonés de la app. El paquete en sí no viene incluido. Para eliminar el
paquete: abrir los ajustes de Minecraft puede provocar un cierre con
error. En ese caso, elimina los datos guardados de Minecraft desde
Ajustes de la consola -> Gestión de datos -> Gestionar datos guardados
(nota: también se eliminarán tus mundos).

Implementado:
- Constructor de advertiseData (240 bytes) y validación del ID de NSA
- Consulta RakNet pong (UDP 19132)
- Gestión de BDS: descarga/extracción del BDS oficial de Windows
  1.26.62.1, generación de server.properties, instalación del mundo
  suministrado por el usuario, inicio/detención
- Retransmisión UDP (reenvío al BDS en localhost + cola poco profunda)
- Firmware del ESP32: basado en NX2 (AP LDN, claves estáticas, enlace
  USB) más un nuevo endpoint UDP (19132) y retransmisión USB; consulta
  firmware/README.md
- Enlace ESP32 <-> PC (host/bedrop_host/esp_link.py; tramas COBS+CRC32,
  comandos de control, implementación de DatagramLink)
- Capa de sesión LDN (host/bedrop_host/session.py + ldn_protocol.py,
  reutilizando la implementación de NX2): tramas de anuncio 802.11 con
  las constantes de Minecraft + advertiseData, autenticación de unión
  (0x88B7 + verificación de desafío), claves por pares en el lado del
  firmware, derivación/instalación de la clave de datos, respuestas
  ARP, gestión de participantes

Material secreto (resuelto):
- La derivación de claves necesita master_key_00 / master_key_12 y las
  fuentes de generación de prod.keys, además de constantes fijas que
  no están en prod.keys: ldn_advertise_source / ldn_data_source /
  ldn_challenge_key. No vienen incluidas con esta herramienta; se leen
  en tiempo de ejecución desde el propio paquete `ldn` del usuario
  (PyPI, kinnay/Yannik, GPL-3.0 -- el mismo paquete que usa
  bedROPldn) mediante host/bedrop_host/secrets.py, que solo analiza el
  código fuente con AST y nunca lo importa ni lo ejecuta. La forma exe
  tampoco las incluye: en el primer uso descarga el paquete `ldn`
  (sdist) de PyPI, verifica su SHA-256, guarda en caché solo
  `ldn/__init__.py` y la licencia en la carpeta del usuario, y analiza
  eso con AST. El protocolo 3 usa master_key_12 (coincidiendo con la
  implementación de referencia; confirmado por la unión en hardware
  real con FW 23.6.0).

Placas compatibles: una placa ESP32-S3 normal debe tener 16 MB de
flash (clase N16R8, 8 MB de PSRAM octal); el firmware S3 normal no
arranca en placas S3 más pequeñas. La ESP32-S3 Super Mini
(ESP32-S3FH4R2, 4 MB de flash / 2 MB de PSRAM quad) tiene una
compilación beta dedicada (selecciona "ESP32-S3 Super Mini (beta)"
en "Placa"); aún no está verificada en hardware real. La ESP32-S2
Mini (LOLIN S2 Mini) también es compatible.

Aún no verificado / limitaciones restantes:
- La compilación beta para ESP32-S3 Super Mini en hardware real
- El envío de la persistencia sin conexión mediante el ESP32 aún no
  está verificado en hardware real
- Las propias consolas del autor no pueden probar la ejecución
  completa en una consola objetivo (las unidades con FW 23.0.1 o
  inferior no tienen ningún amigo en caché; las unidades con un amigo
  en caché están en FW 23.6.0, fuera del alcance). La ejecución
  completa en una consola objetivo fue verificada por Alberto Antonio
  Mariscal, como se indica arriba

## Requisitos previos (lo que debes suministrar)

- **La forma exe no necesita Python** (paquete de PyInstaller; doble
  clic para iniciar la GUI). Se necesita Internet solo en el primer
  alojamiento, para obtener el paquete `ldn` y descargar BDS. Ejecutar
  desde el código fuente necesita **Python 3.12 o posterior** (el
  paquete `ldn` lo requiere; un Python anterior no arrancará).
  Instálalo desde https://www.python.org/downloads/ con la casilla
  "Add python.exe to PATH" marcada. `start-gui.bat` prefiere un Python
  nuevo (3.13 / 3.12) mediante el lanzador py y se detiene con
  indicaciones si solo encuentra uno anterior.
- Minecraft (edición de Switch 1) en la Switch 2 debe ser
  **exactamente v26.62**. Si está por debajo de 26.62, súbelo con la
  igualación oficial de versión local frente a una Switch 1 (no hay
  establecido ningún método sin Switch 1). Nunca actualices en línea:
  eso se pasa a la última versión y no se puede deshacer.
- En un modelo multilingüe, pon el idioma de visualización de
  Minecraft en **inglés** antes de unirte. Para usar un modelo
  japonés doméstico (visualización en japonés), sigue el
  procedimiento de texts del capítulo 2 de la guía en japonés de
  la app después de descargar los archivos y antes de alojar. Para eliminar el paquete: abrir los ajustes de Minecraft
  puede provocar un cierre con error. En ese caso, elimina los datos
  guardados de Minecraft desde Ajustes de la consola -> Gestión de
  datos -> Gestionar datos guardados (nota: también se eliminarán tus
  mundos).
- `prod.keys` de tu propia Switch 1 (suminístralo tú mismo; no viene
  incluido. La herramienta solo toma la ruta del archivo y nunca
  registra su contenido)
- El paquete `ldn` (las constantes LDN fijas se leen de él en tiempo
  de ejecución; no viene incluido. Forma desde código fuente:
  `pip install ldn`; forma exe: se obtiene de PyPI automáticamente en
  el primer uso y se guarda en caché)
- El ID de NSA de un amigo (16 dígitos hexadecimales; al menos un
  amigo debe estar en caché en la consola. Obtenlo tú mismo, por
  ejemplo con nxapi; esta herramienta no actúa como proxy de la
  autenticación de la cuenta Nintendo)
- El mundo + paquete de recursos, bedropFS-kaihen y los archivos de
  kaiHEN para la tarjeta SD (no vienen incluidos; obtén los tres con
  el botón "Download required files" de la GUI desde los repositorios
  oficiales de GitHub -- el `save` de bedROPldn de Belopode,
  https://github.com/Belopode/bedROPldn, bedropFS-kaihen de kayvzXD,
  https://github.com/kayvzXD/bedropFS-kaihen, y los archivos
  oficiales de kaiHEN 20261201.1 para la tarjeta SD de ouncebrew,
  https://github.com/ouncebrew/kaihen -- o consíguelos por tu cuenta)

Más allá de la entrega del paquete, la escalada de privilegios FS, el
inicio de kaiHEN y la persistencia los proporciona bedropFS-kaihen de
kayvzXD; consulta la sección "Persistencia (bedropFS-kaihen)" más
abajo.

## Forma de distribución (exe)

La distribución es la forma exe: extrae
`bedropldn-windows-esp32.zip` y haz doble clic en
`bedrop-ldn-host.exe` (no se necesita Python; pyserial, esptool y el
binario del firmware vienen incluidos). Las imágenes del firmware se
buscan junto al exe en `firmware/bin/` y dentro del paquete
(`sys._MEIPASS`). BDS y la caché de `ldn` viven en la carpeta del
usuario (`%LOCALAPPDATA%\bedropldn-windows-esp32\`). No vienen
incluidos: el paquete `ldn` / las constantes LDN fijas (se obtienen de
PyPI en el primer uso), prod.keys, el mundo/paquete, bedropFS-kaihen,
kaiHEN y BDS. kaiHEN no viene incluido; se obtiene solo al pulsar el
botón "Download required files", con verificación SHA-256.

### Acerca de bedrop-esptool-helper.exe (no lo elimines)

La carpeta de distribución contiene `bedrop-esptool-helper.exe` junto
a `bedrop-ldn-host.exe` (la GUI). Es **necesario** para el botón
"Flash firmware" de la forma exe: si lo eliminas, la grabación del
firmware deja de funcionar. Nunca haces doble clic en él tú mismo; la
GUI lo lanza automáticamente al grabar, así que mantenlo en la misma
carpeta que el exe de la GUI.

Por qué existe: el exe de la GUI es una compilación con ventana, sin
consola y sin stdout utilizable. esptool informa del progreso y los
errores por stdout, así que ejecutarlo dentro del proceso de la GUI
dejaría vacío el registro de la GUI y ocultaría los motivos de fallo.
En su lugar, el mismo código también se compila como un asistente de
consola, lanzado como un proceso independiente cuya salida se canaliza
al registro de la GUI. Se consideró una forma de un solo exe (compilar
la GUI como aplicación de consola, o ejecutar esptool dentro del
proceso), pero la primera dejaría una ventana de consola detrás de la
GUI en todo momento, y la segunda arriesga que el manejo de salida y
la redirección de stdout de esptool se lleven por delante la GUI, así
que por ahora el asistente permanece separado. Comparte el mismo
paquete onedir que la GUI, por lo que el tamaño extra es pequeño.

Compilación (Windows, Python 3.12+):

```
packaging\build-exe.bat
```

Esto produce `dist\bedropldn-windows-esp32\bedrop-ldn-host.exe` y
`dist\bedropldn-windows-esp32.zip` (consulta
`packaging/bedrop-ldn-host.spec` y
`packaging/requirements-build.txt`). GitHub Actions
(`.github/workflows/build-exe.yml`) compila el firmware en el
contenedor ESP-IDF v6.1.1, lo fusiona en una sola imagen, luego
compila el exe en un runner de Windows, empaqueta todo, lo somete a
pruebas de humo (`--internal-esptool version` / `--self-test`) y sube
el zip como artefacto; las etiquetas `v*` también lo adjuntan a la
versión de GitHub.

## Uso

Normalmente todo se hace desde la GUI, en este orden: requisitos
previos -> descargar los archivos necesarios -> ajustes -> alojamiento
-> persistencia.

1. Requisitos previos: confirma todo lo indicado en "Requisitos
   previos" de arriba -- en particular, Minecraft exactamente v26.62
   (nunca actualices en línea), un modelo multilingüe con el idioma de
   visualización de Minecraft puesto en inglés (o el modelo japonés
   doméstico con el procedimiento de texts de la guía en japonés), al menos un amigo en caché en la
   consola, tu propio `prod.keys` y el ID de NSA de ese amigo (16
   dígitos hexadecimales).
2. Descargar los archivos necesarios: en la forma exe, haz doble clic
   en `bedrop-ldn-host.exe` (forma desde código fuente: haz doble clic
   en `start-gui.bat`; se requiere Python 3.12+, las dependencias se
   instalan automáticamente). En la forma exe, mantén
   `bedrop-esptool-helper.exe` en la misma carpeta (eliminarlo rompe
   la grabación del firmware). Pulsa "Download required files" para
   obtener tres elementos desde sus repositorios oficiales de GitHub:
   la carpeta `save` de bedROPldn (Belopode), bedropFS-kaihen
   (kayvzXD) y los archivos oficiales de kaiHEN 20261201.1 para la
   tarjeta SD (ouncebrew, https://github.com/ouncebrew/kaihen). Los
   campos de la carpeta del mundo y de la carpeta de bedropFS-kaihen
   se rellenan automáticamente. Los archivos de kaiHEN se extraen en
   una carpeta `kaihen-sdcard` junto al exe; copia el CONTENIDO de
   esa carpeta en la raíz de la tarjeta SD. kaiHEN no viene incluido;
   se obtiene solo al pulsar el botón, con verificación SHA-256.
3. Ajustes: conecta la placa (ESP32-S3: conector USB nativo, no el
   conector UART; ESP32-S2 Mini: USB-C). El puerto se detecta
   automáticamente; usa "Refresh" o la selección manual si elige el
   incorrecto. Selecciona tu placa en "Board" (ESP32-S3 / ESP32-S3
   Super Mini (beta) / ESP32-S2 Mini) y pulsa "Flash firmware"
   (binario 0.2.0-bedrop incluido para
   la placa seleccionada; si falla, inténtalo de nuevo manteniendo
   pulsado BOOT). Después establece prod.keys, el ID de NSA del amigo
   y el canal.
4. Alojamiento: pulsa "Start hosting". Con el idioma de visualización
   de Minecraft en inglés, abre el juego local inalámbrico en
   Minecraft en la Switch 2, únete al mundo que aparece, recibe el
   paquete y sal del mundo. Detén el alojamiento desde la GUI. (Con el
   idioma de visualización en japonés, el paquete Payload runner no
   se carga. Para eliminar el paquete: abrir los ajustes de Minecraft
   puede provocar un cierre con error. En ese caso, elimina los datos
   guardados de Minecraft desde Ajustes de la consola -> Gestión de
   datos -> Gestionar datos guardados; ten en cuenta que también se
   eliminarán tus mundos.)
5. Persistencia: si quieres la persistencia + kaiHEN, continúa con la
   sección "Persistencia (bedropFS-kaihen)" de abajo (asegúrate de
   haber copiado ya el contenido de `kaihen-sdcard` en la raíz de la
   tarjeta SD en el paso 2).

La GUI cambia entre japonés, inglés, español y portugués, y tiene las
pestañas "Hosting" y "Guide". Los enlaces de la guía se abren en el
navegador, y los ejemplos de comandos reflejan tus entradas (puerto,
rutas, canal, ID de NSA). Como el ID de NSA aparece en el ejemplo de
comando, ten cuidado con compartir pantalla, las capturas de pantalla
y el contenido del portapapeles (el ID de NSA nunca se guarda en un
archivo ni se escribe en el registro). Las ubicaciones de prod.keys y
de la carpeta del mundo (y el canal) se guardan en
%LOCALAPPDATA%\bedropldn-windows-esp32\settings.json y se restauran en
el siguiente inicio (las rutas que ya no existen vuelven a quedar
vacías).

Flujo interno: comprobaciones de requisitos previos -> descarga/
configuración/inicio de BDS -> consulta RakNet pong -> construcción de
advertiseData -> conexión del ESP32 -> inicio de la sesión LDN
(anuncio, espera de autenticación de unión) -> retransmisión UDP ->
visualización de unión/salida. Se necesita Internet solo en el primer
alojamiento, para obtener el paquete ldn y BDS.

### Forma CLI (desarrolladores / usuarios avanzados)

Solo comprobación de requisitos previos (muestra advertiseData):

```
cd host
python -m bedrop_host --nsa-id <16 hex digits> --prod-keys <path to prod.keys> --dry-run
```

Alojamiento:

```
pip install pyserial ldn
python -m bedrop_host --nsa-id <16 hex digits> --prod-keys <path> ^
    --world-dir <world folder> --serial-port COM5
```

Opciones: `--channel 1|6|11` (predeterminado 6), `--world-name`,
`--host-name`, `--server-dir`, `--port`. Los errores por requisitos
previos ausentes incluyen remedios. El contenido de prod.keys y el
material de claves nunca aparecen en los registros. Ctrl+C para
detener.

Pruebas (236):

```
PYTHONPATH=host python -m unittest discover -s tests -v
```

El firmware del ESP32 viene incluido
(firmware/bin/bedrop-firmware-0.2.0-bedrop.bin, imagen fusionada, más
el trío original) y puede grabarse con el botón "Flash firmware" de la
GUI. Consulta firmware/bin/README.md para los pasos de regeneración y
firmware/README.md para los pasos de compilación y los elementos no
verificados.

## Persistencia (bedropFS-kaihen)

Más allá de la entrega del paquete, la escalada de privilegios FS, el
inicio de kaiHEN y la persistencia (semi-untethered: después de una
instalación, solo con Play se llega a kaiHEN, sin PC/ESP32) los
proporciona bedropFS-kaihen de kayvzXD. Esta herramienta no lo incluye.
Obtenlo con el botón "Download required files" de la GUI desde
https://github.com/kayvzXD/bedropFS-kaihen (repositorio oficial; el
campo de la carpeta se rellena automáticamente) -- ese mismo botón
también obtiene los archivos oficiales de kaiHEN 20261201.1 para la
tarjeta SD (ouncebrew, https://github.com/ouncebrew/kaihen),
extraídos en una carpeta `kaihen-sdcard` junto al exe; copia el
CONTENIDO de esa carpeta en la raíz de la tarjeta SD. kaiHEN no viene
incluido; se obtiene solo al pulsar el botón, con verificación
SHA-256. O consigue bedropFS-kaihen por tu cuenta y apunta la sección
de persistencia de la GUI a esa carpeta; la GUI valida los artefactos
precompilados de `dist/persist/` y envía la carga útil de
instalación/desinstalación al ejecutor (TCP 9026) mientras Minecraft
muestra "Awaiting payload". Cada vez aparece un diálogo de
confirmación del riesgo de brick.

Dos métodos de envío: **ESP32 sin conexión** (recomendado) -- con el
nuevo firmware (0.2.0-bedrop) grabado, pulsa "Start offline AP" en la
GUI y el ESP32 levanta un AP aislado (SSID `bedrop-offline`, contraseña
`bedrop1234`, DHCP, sin NAT). Une la consola a ese SSID y la carga útil
se retransmite PC -> USB -> ESP32 -> consola:9026 sin que la consola
toque nunca Internet (la IP asignada por DHCP se rellena
automáticamente en la GUI; exclusivo con el alojamiento LDN). O la LAN
normal (PC y consola en la misma LAN). El envío sin conexión aún no
está verificado en hardware real.

Advertencia: es posible provocar un brick; una oleada fallida puede
escribir en una dirección de heap desconocida y el riesgo no es cero.
Lee primero
https://github.com/kayvzXD/bedropFS-kaihen/blob/main/BRICK_RISKS.md.
Objetivo: firmware 23.0.1 o inferior y Minecraft exactamente 26.62,
con un amigo en caché y los archivos de kaiHEN en la tarjeta SD.

La ejecución completa en una consola objetivo (FW 23.0.1, Minecraft
26.62, un amigo en caché, ESP32-S2 Mini) fue verificada por Alberto
Antonio Mariscal: 12/12 uniones correctas, y la persistencia + kaiHEN +
hbmenu confirmados. Las propias consolas del autor no pueden probar la
ejecución completa (las unidades con FW 23.0.1 o inferior no tienen
ningún amigo en caché; las unidades con un amigo en caché están en FW
23.6.0, fuera del alcance), y el envío de la persistencia sin conexión
mediante el ESP32 aún no está verificado en hardware real.

## Créditos

- Belopode -- bedROPldn (método de host LDN; fuente del formato y las
  constantes de advertiseData)
  https://github.com/Belopode/bedROPldn
- falsidge -- bedROP (empaquetado / instalador)
  https://github.com/falsidge/bedROP
- Gezine -- el exploit original
- safenut -- panorama personalizado / interfaz dentro del juego
- kinnay / Yannik -- el paquete ldn (GPL-3.0); fuente de las
  constantes LDN fijas y referencia para la derivación de claves
  (master_key_12 para el protocolo 3)
  https://github.com/kinnay/LDN
- kayvzXD -- bedropFS-kaihen (puerto FS + kaiHEN y persistencia;
  consulta su README para los créditos de origen)
  https://github.com/kayvzXD/bedropFS-kaihen
- ouncebrew -- kaiHEN
  https://github.com/ouncebrew/kaihen
- Alberto Antonio Mariscal -- puerto para ESP32-S2 Mini (transporte
  TinyUSB CDC y configuración S2; verificado en hardware real,
  incluida la ejecución completa en una consola objetivo indicada
  arriba)
  https://github.com/amariscalc/bedropldn-windows-esp32

El código de esta herramienta se escribió de forma independiente,
tomando como referencia el formato y las constantes de advertiseData;
no se copió código de bedROP / bedROPldn.

## Licencia

GPL-3.0 (coincidiendo con bedROPldn). Consulta el archivo LICENSE
incluido. prod.keys, el firmware de Nintendo, los volcados de juegos
y el mundo/paquete nunca se incluyen ni se redistribuyen de ninguna
forma.
