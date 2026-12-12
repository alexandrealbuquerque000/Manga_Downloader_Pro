# Segurança

## Versões suportadas

Somente a versão mais recente publicada em
[Releases](https://github.com/alexandrealbuquerque000/Manga_Downloader_Pro/releases)
recebe correções de segurança.

## Como relatar uma vulnerabilidade

Não abra uma issue pública com detalhes exploráveis. Use a aba
**Security > Report a vulnerability** deste repositório (relato privado) ou
fale diretamente com o mantenedor. Inclua a versão do programa, o sistema
operacional e os passos para reproduzir.

## Práticas do projeto

- Dependências atualizadas via Dependabot (pip e GitHub Actions).
- Release com checksum SHA256 do pacote para conferência de integridade.
- O programa não coleta telemetria, não salva links colados e rejeita URLs
  com credenciais embutidas.
