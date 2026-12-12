# Frontend NFS-e

Interface local em português brasileiro para cadastrar um emissor, enviar o certificado digital e emitir uma nota fiscal de serviço.

## Executar

Com a API do projeto em execução, rode os comandos nesta pasta com Node.js 22 ou superior.

```sh
npm ci
npm run dev
```

Abra <http://127.0.0.1:3000>.

1. Informe o CNPJ. Para o primeiro uso, abra **Cadastrar emissor** e salve os dados do emissor.
2. Selecione o arquivo `.pfx`, informe a senha do certificado e clique em **Salvar certificado**.
3. Preencha os dados da nota e clique em **Enviar NFS-e**. A página acompanha a emissão e oferece o XML quando ele estiver disponível.

Por padrão, a interface conecta à API em `http://127.0.0.1:8000`. O servidor Next.js usa o `NFSE_API_TOKEN` do arquivo `.env` na raiz do projeto. Para configurar outro endereço ou token, copie `.env.example` para `.env.local` nesta pasta e reinicie o frontend. A interface inicia apenas no endereço local.

O indicador no cabeçalho mostra se a API está no ambiente simulado ou em Produção Restrita.

Para o teste de São Paulo, clique em **Preencher teste de Programação em São Paulo**. Depois de cadastrar o emissor e salvar o certificado, preencha o endereço do tomador e informe a competência. Clique em **Consultar no ADN** para confirmar o código municipal antes do envio. Os municípios, serviços nacionais e códigos NBS são pesquisáveis por nome ou por código.
