
import { NextResponse } from 'next/server';
import { supabaseAdmin } from '../../../../src/lib/supabase/admin';

export const runtime = 'nodejs';

export async function POST(request) {
    try {
        const body = await request.json();

        const { reportId, voterId, voto } = body;

        // Valida os dados recebidos.
        const uuidRegex =
            /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

        if (
            !uuidRegex.test(reportId || '') ||
            !uuidRegex.test(voterId || '') ||
            !['confirmar', 'contestar'].includes(voto)
        ) {
            return NextResponse.json(
                { erro: 'Dados de votação inválidos.' },
                { status: 400 }
            );
        }

        // Confere se o reporte existe.
        const { data: relato, error: erroRelato } = await supabaseAdmin
            .from('community_reports')
            .select('id')
            .eq('id', reportId)
            .maybeSingle();

        if (erroRelato) {
            throw erroRelato;
        }

        if (!relato) {
            return NextResponse.json(
                { erro: 'Reporte não encontrado.' },
                { status: 404 }
            );
        }

        // Registra o voto ou atualiza o voto anterior.
        const { data, error } = await supabaseAdmin
            .from('community_report_votes')
            .upsert(
                {
                    report_id: reportId,
                    voter_id: voterId,
                    voto,
                    updated_at: new Date().toISOString()
                },
                {
                    onConflict: 'report_id,voter_id'
                }
            )
            .select('report_id, voto, updated_at')
            .single();

        if (error) {
            throw error;
        }

        return NextResponse.json({
            sucesso: true,
            mensagem: 'Voto registrado.',
            voto: data
        });

    } catch (erro) {
        console.error('Erro na API de votação:', erro);

        return NextResponse.json(
            { erro: 'Não foi possível registrar o voto.' },
            { status: 500 }
        );
    }
}
