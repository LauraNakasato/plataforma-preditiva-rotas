const VALORES_PLACEHOLDER = new Set([
    'sua_chave_aqui',
    'sua_chave_secreta_aqui',
    'sua_chave_privada_real',
    'sua_chave_publica',
    'https://seu-projeto.supabase.co',
    'https://placeholder.supabase.co',
    'placeholder',
]);

function valorInvalido(valor: string | undefined): boolean {
    if (!valor) return true;
    const limpo = valor.trim();
    if (!limpo) return true;
    return VALORES_PLACEHOLDER.has(limpo.toLowerCase());
}

/**
 * Valida se todas as variáveis obrigatórias do Supabase (incluindo a chave privada
 * SUPABASE_SERVICE_ROLE_KEY) estão configuradas antes de compilar ou iniciar o servidor.
 * Caso contrário, exibe um alerta detalhado no terminal e interrompe a execução.
 */
export function validarAmbienteSupabase(): void {
    const variaveisObrigatorias = [
        {
            nome: 'NEXT_PUBLIC_SUPABASE_URL',
            descricao: 'URL do projeto no Supabase',
            valor: process.env.NEXT_PUBLIC_SUPABASE_URL,
        },
        {
            nome: 'NEXT_PUBLIC_SUPABASE_ANON_KEY',
            descricao: 'Chave pública (anon / publishable) do Supabase',
            valor: process.env.NEXT_PUBLIC_SUPABASE_ANON_KEY,
        },
        {
            nome: 'SUPABASE_SERVICE_ROLE_KEY',
            descricao: 'Chave privada administrativa (service_role / secret) obrigatória no servidor',
            valor: process.env.SUPABASE_SERVICE_ROLE_KEY,
        },
    ];

    const ausentes = variaveisObrigatorias.filter((item) => valorInvalido(item.valor));

    if (ausentes.length === 0) {
        return;
    }

    const listaAusentes = ausentes
        .map((item) => `  ✖ ${item.nome} — ${item.descricao}`)
        .join('\n');

    const alerta = [
        '',
        '================================================================================',
        '🚨 [ALERTA DE EXECUÇÃO] CONFIGURAÇÃO DO SUPABASE INCOMPLETA',
        '--------------------------------------------------------------------------------',
        'A compilação/execução do servidor foi interrompida preventivamente para evitar',
        'erros internos (HTTP 500) nas rotas de API (/api/reportes e /api/reportes/votar).',
        '',
        'Variáveis ausentes ou inválidas no ambiente (.env.local):',
        listaAusentes,
        '',
        'Como corrigir:',
        '  1. Acesse o painel do Supabase -> Project Settings -> API (ou API Keys).',
        '  2. Copie a chave privada "service_role" (ou "sb_secret_...").',
        '  3. Preencha no arquivo .env.local na raiz do projeto:',
        '     SUPABASE_SERVICE_ROLE_KEY=sua_chave_privada_real',
        '================================================================================',
        '',
    ].join('\n');

    console.error(alerta);

    if (typeof process !== 'undefined' && typeof process.exit === 'function') {
        process.exit(1);
    }

    throw new Error('Execução abortada: SUPABASE_SERVICE_ROLE_KEY ou variáveis do Supabase ausentes.');
}
