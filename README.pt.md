# bedropldn-windows-esp32

[English](README.md) | [日本語](README.ja.md) | [Español](README.es.md) | Português

![Hosting](docs/screenshot-pt.png)

![Guide](docs/screenshot-pt-guide.png)

Um host LDN de bedROP para Windows + ESP32-S3 / ESP32-S2 Mini.

Ele substitui a configuração do bedROPldn baseada em Linux + um
adaptador Wi-Fi capaz de injeção por um ESP32-S3 ou um ESP32-S2 Mini
(LOLIN S2 Mini; ponto de acesso LDN + retransmissão UDP) e um
aplicativo Windows (gerenciamento do BDS + retransmissão + GUI), de
modo que o bedROP pode ser entregue a um Switch 2 (Minecraft v26.62)
sem um Switch 1 modificado como host.

## Estado atual

Estão implementados a CLI/GUI do host Windows, o firmware do ESP32, a
camada de sessão LDN do lado do host e o tratamento do material
secreto. Em hardware real (um modelo multilíngue com FW 23.6.0 que já
havia estado online, Minecraft 26.62), o processo completo está
verificado: iniciar a hospedagem -> o mundo aparece -> entrar ->
download do pacote de 7,4 MB -> instalação concluída.

Além disso, uma execução completa em um console alvo foi verificada
por Alberto Antonio Mariscal (FW 23.0.1, Minecraft 26.62, um amigo em
cache, ESP32-S2 Mini): 12/12 entradas bem-sucedidas, e a persistência
+ kaiHEN + hbmenu confirmados. Os próprios consoles do autor não
podem testar a execução completa (as unidades com FW 23.0.1 ou
inferior não têm nenhum amigo em cache; as unidades com um amigo em
cache estão no FW 23.6.0, fora do escopo). O envio da persistência
offline pelo ESP32 ainda não foi verificado em hardware real.

Notas dos testes em hardware real: o console em que funcionou era um
modelo multilíngue. Com o idioma de exibição do Minecraft em japonês,
o pacote Payload runner não carrega depois da instalação ("Failed to
load resource pack"); com o idioma de exibição em inglês, ele
carrega. Em um modelo multilíngue, troque o idioma de exibição para
inglês. Para usar um modelo japonês doméstico (exibição em japonês),
siga o procedimento de texts do capítulo 2 do guia em japonês do app. O pacote em si
não vem incluído. Para excluir o pacote: abrir as configurações do
Minecraft pode causar um fechamento com erro. Nesse caso, exclua os
dados salvos do Minecraft em Configurações do console ->
Gerenciamento de dados -> Gerenciar dados salvos (observação: seus
mundos também serão excluídos).

Implementado:
- Construtor de advertiseData (240 bytes) e validação do ID de NSA
- Consulta RakNet pong (UDP 19132)
- Gerenciamento do BDS: download/extração do BDS oficial do Windows
  1.26.62.1, geração de server.properties, instalação do mundo
  fornecido pelo usuário, iniciar/parar
- Retransmissão UDP (encaminhamento para o BDS em localhost + fila
  rasa)
- Firmware do ESP32: baseado no NX2 (AP LDN, chaves estáticas, link
  USB) mais um novo endpoint UDP (19132) e retransmissão USB; veja
  firmware/README.md
- Link ESP32 <-> PC (host/bedrop_host/esp_link.py; quadros COBS+CRC32,
  comandos de controle, implementação de DatagramLink)
- Camada de sessão LDN (host/bedrop_host/session.py + ldn_protocol.py,
  reutilizando a implementação do NX2): quadros de anúncio 802.11 com
  as constantes do Minecraft + advertiseData, autenticação de entrada
  (0x88B7 + verificação de desafio), chaves aos pares no lado do
  firmware, derivação/instalação da chave de dados, respostas ARP,
  gerenciamento de participantes

Material secreto (resolvido):
- A derivação de chaves precisa de master_key_00 / master_key_12 e
  das fontes de geração do prod.keys, além de constantes fixas que
  não estão no prod.keys: ldn_advertise_source / ldn_data_source /
  ldn_challenge_key. Elas não vêm incluídas com esta ferramenta; são
  lidas em tempo de execução do próprio pacote `ldn` do usuário
  (PyPI, kinnay/Yannik, GPL-3.0 -- o mesmo pacote que o bedROPldn
  usa) por meio de host/bedrop_host/secrets.py, que apenas analisa o
  código-fonte com AST e nunca o importa nem o executa. A forma exe
  também não as inclui: no primeiro uso, baixa o pacote `ldn`
  (sdist) do PyPI, verifica seu SHA-256, guarda em cache apenas
  `ldn/__init__.py` e a licença na pasta do usuário, e analisa isso
  com AST. O protocolo 3 usa master_key_12 (correspondendo à
  implementação de referência; confirmado pela entrada em hardware
  real no FW 23.6.0).

Placas compatíveis: uma placa ESP32-S3 normal precisa ter 16 MB de
flash (classe N16R8, 8 MB de PSRAM octal); o firmware S3 normal não
inicializa em placas S3 menores. A ESP32-S3 Super Mini
(ESP32-S3FH4R2, 4 MB de flash / 2 MB de PSRAM quad) tem uma
compilação beta dedicada (selecione "ESP32-S3 Super Mini (beta)" em
"Placa"); ela ainda não foi verificada em hardware real. A ESP32-S2
Mini (LOLIN S2 Mini) também é compatível.

Ainda não verificado / limitações restantes:
- A compilação beta para ESP32-S3 Super Mini em hardware real
- O envio da persistência offline pelo ESP32 ainda não foi verificado
  em hardware real
- Os próprios consoles do autor não podem testar a execução completa
  em um console alvo (as unidades com FW 23.0.1 ou inferior não têm
  nenhum amigo em cache; as unidades com um amigo em cache estão no
  FW 23.6.0, fora do escopo). A execução completa em um console alvo
  foi verificada por Alberto Antonio Mariscal, como indicado acima

## Pré-requisitos (o que você fornece)

- **A forma exe não precisa de Python** (pacote do PyInstaller; clique
  duas vezes para iniciar a GUI). Internet é necessária apenas na
  primeira hospedagem, para buscar o pacote `ldn` e baixar o BDS.
  Executar a partir do código-fonte precisa de **Python 3.12 ou mais
  recente** (o pacote `ldn` exige isso; um Python mais antigo não vai
  iniciar). Instale-o de https://www.python.org/downloads/ com a
  caixa "Add python.exe to PATH" marcada. `start-gui.bat` prefere um
  Python novo (3.13 / 3.12) por meio do lançador py e para com
  orientações se apenas um mais antigo for encontrado.
- O Minecraft (edição do Switch 1) no Switch 2 deve ser **exatamente
  v26.62**. Se estiver abaixo de 26.62, eleve-o com a correspondência
  oficial de versão local em relação a um Switch 1 (nenhum método sem
  Switch 1 está estabelecido). Nunca atualize online: isso passa para
  a versão mais recente e não pode ser desfeito.
- Em um modelo multilíngue, defina o idioma de exibição do Minecraft
  como **inglês** antes de entrar. Para usar um modelo japonês
  doméstico (exibição em japonês), siga o procedimento de texts do
  capítulo 2 do guia em japonês do app depois de baixar os arquivos
  e antes de hospedar.
  Para excluir o pacote: abrir as configurações do Minecraft pode
  causar um fechamento com erro. Nesse caso, exclua os dados salvos
  do Minecraft em Configurações do console -> Gerenciamento de dados
  -> Gerenciar dados salvos (observação: seus mundos também serão
  excluídos).
- `prod.keys` do seu próprio Switch 1 (forneça você mesmo; não vem
  incluído. A ferramenta apenas recebe o caminho do arquivo e nunca
  registra seu conteúdo)
- O pacote `ldn` (as constantes LDN fixas são lidas dele em tempo de
  execução; não vem incluído. Forma a partir do código-fonte:
  `pip install ldn`; forma exe: buscado do PyPI automaticamente no
  primeiro uso e guardado em cache)
- O ID de NSA de um amigo (16 dígitos hexadecimais; pelo menos um
  amigo deve estar em cache no console. Obtenha-o você mesmo, por
  exemplo com nxapi; esta ferramenta não atua como proxy da
  autenticação da conta Nintendo)
- O mundo + pacote de recursos, o bedropFS-kaihen e os arquivos do
  kaiHEN para o cartão SD (não vêm incluídos; busque os três com o
  botão "Download required files" da GUI nos repositórios oficiais do
  GitHub -- o `save` do bedROPldn de Belopode,
  https://github.com/Belopode/bedROPldn, o bedropFS-kaihen de
  kayvzXD, https://github.com/kayvzXD/bedropFS-kaihen, e os arquivos
  oficiais do kaiHEN 20261201.1 para o cartão SD de ouncebrew,
  https://github.com/ouncebrew/kaihen -- ou obtenha-os por conta
  própria)

Além da entrega do pacote, a escalação de privilégios FS, a
inicialização do kaiHEN e a persistência são fornecidas pelo
bedropFS-kaihen de kayvzXD; veja a seção "Persistência
(bedropFS-kaihen)" abaixo.

## Forma de distribuição (exe)

A distribuição é a forma exe: extraia `bedropldn-windows-esp32.zip` e
clique duas vezes em `bedrop-ldn-host.exe` (não é necessário Python;
pyserial, esptool e o binário do firmware vêm incluídos). As imagens
do firmware são procuradas ao lado do exe em `firmware/bin/` e dentro
do pacote (`sys._MEIPASS`). O BDS e o cache do `ldn` ficam na pasta do
usuário (`%LOCALAPPDATA%\bedropldn-windows-esp32\`). Não vêm
incluídos: o pacote `ldn` / as constantes LDN fixas (buscados do PyPI
no primeiro uso), prod.keys, o mundo/pacote, o bedropFS-kaihen, o
kaiHEN e o BDS. O kaiHEN não vem incluído; ele é buscado apenas ao
pressionar o botão "Download required files", com verificação SHA-256.

### Sobre bedrop-esptool-helper.exe (não o exclua)

A pasta de distribuição contém `bedrop-esptool-helper.exe` ao lado de
`bedrop-ldn-host.exe` (a GUI). Ele é **necessário** para o botão
"Flash firmware" da forma exe: exclua-o e a gravação do firmware
deixa de funcionar. Você nunca clica duas vezes nele; a GUI o inicia
automaticamente ao gravar, portanto mantenha-o na mesma pasta que o
exe da GUI.

Por que ele existe: o exe da GUI é uma compilação com janela, sem
console e sem stdout utilizável. O esptool relata o progresso e os
erros em stdout, portanto executá-lo dentro do processo da GUI
deixaria o registro da GUI vazio e esconderia os motivos de falha. Em
vez disso, o mesmo código também é compilado como um auxiliar de
console, iniciado como um processo separado cuja saída é canalizada
para o registro da GUI. Uma forma de exe único foi considerada
(compilar a GUI como aplicativo de console, ou executar o esptool
dentro do processo), mas a primeira deixaria uma janela de console
atrás da GUI o tempo todo, e a segunda arrisca que o tratamento de
saída e o redirecionamento de stdout do esptool derrubem a GUI junto,
portanto por enquanto o auxiliar permanece separado. Ele compartilha
o mesmo pacote onedir da GUI, portanto o tamanho extra é pequeno.

Compilação (Windows, Python 3.12+):

```
packaging\build-exe.bat
```

Isso produz `dist\bedropldn-windows-esp32\bedrop-ldn-host.exe` e
`dist\bedropldn-windows-esp32.zip` (veja
`packaging/bedrop-ldn-host.spec` e
`packaging/requirements-build.txt`). O GitHub Actions
(`.github/workflows/build-exe.yml`) compila o firmware no contêiner
ESP-IDF v6.1.1, mescla-o em uma única imagem, depois compila o exe em
um runner Windows, empacota tudo, faz testes de fumaça
(`--internal-esptool version` / `--self-test`) e envia o zip como
artefato; tags `v*` também o anexam à versão do GitHub.

## Uso

Normalmente tudo é feito pela GUI, nesta ordem: pré-requisitos ->
baixar os arquivos necessários -> configurações -> hospedagem ->
persistência.

1. Pré-requisitos: confirme tudo em "Pré-requisitos" acima -- em
   especial, Minecraft exatamente v26.62 (nunca atualize online), um
   modelo multilíngue com o idioma de exibição do Minecraft definido
   como inglês (ou o modelo japonês doméstico com o procedimento de
   texts do guia em japonês), pelo
   menos um amigo em cache no console, seu próprio `prod.keys` e o ID
   de NSA desse amigo (16 dígitos hexadecimais).
2. Baixar os arquivos necessários: na forma exe, clique duas vezes em
   `bedrop-ldn-host.exe` (forma a partir do código-fonte: clique duas
   vezes em `start-gui.bat`; Python 3.12+ é necessário, as
   dependências são instaladas automaticamente). Na forma exe,
   mantenha `bedrop-esptool-helper.exe` na mesma pasta (excluí-lo
   quebra a gravação do firmware). Pressione "Download required
   files" para buscar três itens em seus repositórios oficiais do
   GitHub: a pasta `save` do bedROPldn (Belopode), o bedropFS-kaihen
   (kayvzXD) e os arquivos oficiais do kaiHEN 20261201.1 para o cartão
   SD (ouncebrew, https://github.com/ouncebrew/kaihen). Os campos da
   pasta do mundo e da pasta do bedropFS-kaihen são preenchidos
   automaticamente. Os arquivos do kaiHEN são extraídos para uma
   pasta `kaihen-sdcard` ao lado do exe; copie o CONTEÚDO dessa pasta
   para a raiz do cartão SD. O kaiHEN não vem incluído; ele é buscado
   apenas ao pressionar o botão, com verificação SHA-256.
3. Configurações: conecte a placa (ESP32-S3: conector USB nativo, não
   o conector UART; ESP32-S2 Mini: USB-C). A porta é detectada
   automaticamente; use "Refresh" ou a seleção manual se ela escolher
   a errada. Selecione sua placa em "Board" (ESP32-S3 / ESP32-S3 Super
   Mini (beta) / ESP32-S2 Mini) e pressione "Flash firmware"
   (binário 0.2.0-bedrop incluído para a
   placa selecionada; se falhar, tente novamente mantendo BOOT
   pressionado). Depois defina prod.keys, o ID de NSA do amigo e o
   canal.
4. Hospedagem: pressione "Start hosting". Com o idioma de exibição do
   Minecraft em inglês, abra o jogo local sem fio no Minecraft no
   Switch 2, entre no mundo que aparece, receba o pacote e saia do
   mundo. Pare a hospedagem pela GUI. (Com o idioma de exibição em
   japonês, o pacote Payload runner não carrega. Para excluir o
   pacote: abrir as configurações do Minecraft pode causar um
   fechamento com erro. Nesse caso, exclua os dados salvos do
   Minecraft em Configurações do console -> Gerenciamento de dados
   -> Gerenciar dados salvos; observe que seus mundos também serão
   excluídos.)
5. Persistência: se você quiser persistência + kaiHEN, continue com a
   seção "Persistência (bedropFS-kaihen)" abaixo (certifique-se de já
   ter copiado o conteúdo de `kaihen-sdcard` para a raiz do cartão SD
   no passo 2).

A GUI alterna entre japonês, inglês, espanhol e português, e tem as
abas "Hosting" e "Guide". Os links do guia abrem no navegador, e os
exemplos de comandos refletem suas entradas (porta, caminhos, canal,
ID de NSA). Como o ID de NSA aparece no exemplo de comando, tenha
cuidado com compartilhamento de tela, capturas de tela e conteúdo da
área de transferência (o ID de NSA nunca é salvo em arquivo nem
escrito no registro). Os locais do prod.keys e da pasta do mundo (e o
canal) são salvos em
%LOCALAPPDATA%\bedropldn-windows-esp32\settings.json e restaurados na
próxima inicialização (caminhos que não existem mais voltam a ficar
vazios).

Fluxo interno: verificações de pré-requisitos -> download/
configuração/inicialização do BDS -> consulta RakNet pong ->
construção do advertiseData -> conexão do ESP32 -> início da sessão
LDN (anúncio, espera pela autenticação de entrada) -> retransmissão
UDP -> exibição de entrada/saída. Internet é necessária apenas na
primeira hospedagem, para buscar o pacote ldn e o BDS.

### Forma CLI (desenvolvedores / usuários avançados)

Apenas verificação de pré-requisitos (mostra o advertiseData):

```
cd host
python -m bedrop_host --nsa-id <16 hex digits> --prod-keys <path to prod.keys> --dry-run
```

Hospedagem:

```
pip install pyserial ldn
python -m bedrop_host --nsa-id <16 hex digits> --prod-keys <path> ^
    --world-dir <world folder> --serial-port COM5
```

Opções: `--channel 1|6|11` (padrão 6), `--world-name`,
`--host-name`, `--server-dir`, `--port`. Erros por pré-requisitos
ausentes incluem soluções. O conteúdo do prod.keys e o material de
chaves nunca aparecem nos registros. Ctrl+C para parar.

Testes (236):

```
PYTHONPATH=host python -m unittest discover -s tests -v
```

O firmware do ESP32 vem incluído
(firmware/bin/bedrop-firmware-0.2.0-bedrop.bin, imagem mesclada, mais
o trio original) e pode ser gravado com o botão "Flash firmware" da
GUI. Veja firmware/bin/README.md para as etapas de regeneração e
firmware/README.md para as etapas de compilação e itens não
verificados.

## Persistência (bedropFS-kaihen)

Além da entrega do pacote, a escalação de privilégios FS, a
inicialização do kaiHEN e a persistência (semi-untethered: depois de
uma instalação, apenas o Play chega ao kaiHEN, sem PC/ESP32) são
fornecidas pelo bedropFS-kaihen de kayvzXD. Esta ferramenta não o
inclui. Busque-o com o botão "Download required files" da GUI em
https://github.com/kayvzXD/bedropFS-kaihen (repositório oficial; o
campo da pasta é preenchido automaticamente) -- esse mesmo botão
também busca os arquivos oficiais do kaiHEN 20261201.1 para o cartão
SD (ouncebrew, https://github.com/ouncebrew/kaihen), extraídos para
uma pasta `kaihen-sdcard` ao lado do exe; copie o CONTEÚDO dessa
pasta para a raiz do cartão SD. O kaiHEN não vem incluído; ele é
buscado apenas ao pressionar o botão, com verificação SHA-256. Ou
obtenha o bedropFS-kaihen por conta própria e aponte a seção de
persistência da GUI para essa pasta; a GUI valida os artefatos
pré-compilados de `dist/persist/` e envia a carga útil de
instalação/desinstalação ao executor (TCP 9026) enquanto o Minecraft
mostra "Awaiting payload". Um diálogo de confirmação de risco de
brick aparece todas as vezes.

Dois métodos de envio: **ESP32 offline** (recomendado) -- com o novo
firmware (0.2.0-bedrop) gravado, pressione "Start offline AP" na GUI e
o ESP32 levanta um AP isolado (SSID `bedrop-offline`, senha
`bedrop1234`, DHCP, sem NAT). Conecte o console a esse SSID e a carga
útil é retransmitida PC -> USB -> ESP32 -> console:9026 sem que o
console toque a Internet (o IP atribuído por DHCP é preenchido
automaticamente na GUI; exclusivo com a hospedagem LDN). Ou a LAN
normal (PC e console na mesma LAN). O envio offline ainda não foi
verificado em hardware real.

Aviso: brick é possível; uma onda que falha pode escrever em um
endereço de heap desconhecido e o risco não é zero. Leia primeiro
https://github.com/kayvzXD/bedropFS-kaihen/blob/main/BRICK_RISKS.md.
Alvo: firmware 23.0.1 ou inferior e Minecraft exatamente 26.62, com um
amigo em cache e os arquivos do kaiHEN no cartão SD.

A execução completa em um console alvo (FW 23.0.1, Minecraft 26.62, um
amigo em cache, ESP32-S2 Mini) foi verificada por Alberto Antonio
Mariscal: 12/12 entradas bem-sucedidas, e a persistência + kaiHEN +
hbmenu confirmados. Os próprios consoles do autor não podem testar a
execução completa (as unidades com FW 23.0.1 ou inferior não têm
nenhum amigo em cache; as unidades com um amigo em cache estão no FW
23.6.0, fora do escopo), e o envio da persistência offline pelo ESP32
ainda não foi verificado em hardware real.

## Créditos

- Belopode -- bedROPldn (método de host LDN; fonte do formato e das
  constantes do advertiseData)
  https://github.com/Belopode/bedROPldn
- falsidge -- bedROP (empacotamento / instalador)
  https://github.com/falsidge/bedROP
- Gezine -- o exploit original
- safenut -- panorama personalizado / interface no jogo
- kinnay / Yannik -- o pacote ldn (GPL-3.0); fonte das constantes LDN
  fixas e referência para a derivação de chaves (master_key_12 para o
  protocolo 3)
  https://github.com/kinnay/LDN
- kayvzXD -- bedropFS-kaihen (port FS + kaiHEN e persistência; veja
  seu README para os créditos de origem)
  https://github.com/kayvzXD/bedropFS-kaihen
- ouncebrew -- kaiHEN
  https://github.com/ouncebrew/kaihen
- Alberto Antonio Mariscal -- port para ESP32-S2 Mini (transporte
  TinyUSB CDC e configuração S2; verificado em hardware real,
  incluindo a execução completa em um console alvo indicada acima)
  https://github.com/amariscalc/bedropldn-windows-esp32

O código desta ferramenta foi escrito de forma independente,
referenciando o formato e as constantes do advertiseData; nenhum
código do bedROP / bedROPldn foi copiado.

## Licença

GPL-3.0 (correspondendo ao bedROPldn). Veja o arquivo LICENSE
incluído. prod.keys, firmware da Nintendo, dumps de jogos e o
mundo/pacote nunca são incluídos nem redistribuídos de nenhuma forma.
