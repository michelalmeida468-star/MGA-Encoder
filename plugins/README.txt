MGA Processador VST2
=====================

O MGA Encoder procura automaticamente a DLL com o nome exato:

    plugins/MGA Processador.dll

Coloque a DLL VST2 de 64 bits nesta pasta antes de compilar/instalar o MGA Encoder.
O instalador inclui a DLL quando ela estiver presente durante a compilação.

Se a DLL já estiver instalada em uma das pastas VST2 comuns do Windows, o Encoder
também tenta localizá-la automaticamente. Cada estação carrega sua própria
instância do plugin em processo auxiliar separado.

O processamento DSP interno do Encoder está desativado. Permanecem ativos o
ganho de entrada, o ganho de saída e o limiter final de segurança.
