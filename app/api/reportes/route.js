
import { NextResponse } from 'next/server';
import { randomUUID } from 'node:crypto';
import { supabaseAdmin } from '../../../src/lib/supabase/admin';

export const runtime = 'nodejs';

const BUCKET = 'Reportes_app';
const LIMITE_FOTO = 5 * 1024 * 1024;
const VALIDADE_REPORTE_HORAS = 4;

const TIPOS_PERMITIDOS = {
    'image/jpeg': 'jpg',
    'image/png': 'png',
    'image/webp': 'webp'
};

export async function POST(request) {
    let caminhoFoto = null;

    try {
        const formData = await request.formData();

        // Recebe e valida as coordenadas.
        const latitudeBruta = formData.get('latitude');
        const longitudeBruta = formData.get('longitude');

        const latitude = Number(latitudeBruta);
        const longitude = Number(longitudeBruta);

        if (
            latitudeBruta === null || latitudeBruta.trim() === '' ||
            longitudeBruta === null || longitudeBruta.trim() === '' ||
            !Number.isFinite(latitude) ||
            !Number.isFinite(longitude) ||
            latitude < -90 || latitude > 90 ||
            longitude < -180 || longitude > 180
        ) {
            return NextResponse.json(
                { erro: 'Localização inválida.' },
                { status: 400 }
            );
        }

        // Recebe categoria e descrição.
        const categoria = String(
            formData.get('categoria') ||
            formData.get('categoria_nome') ||
            formData.get('tipo_incidente') ||
            ''
        ).trim();

        const descricao = String(
            formData.get('descricao') || ''
        ).trim();

        const foto = formData.get('foto');

        if (!categoria || categoria.length > 100) {
            return NextResponse.json(
                { erro: 'Categoria inválida.' },
                { status: 400 }
            );
        }

        if (descricao.length > 2000) {
            return NextResponse.json(
                { erro: 'A descrição deve ter no máximo 2000 caracteres.' },
                { status: 400 }
            );
        }

        let fotoPath = null;
        let fotoUrl = null;

        // Valida e envia a foto ao bucket do Supabase Storage.
        if (foto && typeof foto !== 'string' && foto.size > 0) {
            const extensao = TIPOS_PERMITIDOS[foto.type];

            if (!extensao) {
                return NextResponse.json(
                    { erro: 'Formato inválido. Envie JPG, PNG ou WebP.' },
                    { status: 400 }
                );
            }

            if (foto.size > LIMITE_FOTO) {
                return NextResponse.json(
                    { erro: 'A foto deve ter no máximo 5 MB.' },
                    { status: 400 }
                );
            }

            caminhoFoto = `relatos/${randomUUID()}.${extensao}`;

            const arquivo = Buffer.from(
                await foto.arrayBuffer()
            );

            const { error: erroUpload } = await supabaseAdmin
                .storage
                .from(BUCKET)
                .upload(caminhoFoto, arquivo, {
                    contentType: foto.type,
                    upsert: false
                });

            if (erroUpload) {
                throw new Error(
                    `Falha no envio da foto: ${erroUpload.message}`
                );
            }

            fotoPath = caminhoFoto;

            const { data: dadosPublicos } = supabaseAdmin
                .storage
                .from(BUCKET)
                .getPublicUrl(caminhoFoto);

            fotoUrl = dadosPublicos?.publicUrl || null;
        }

        // Define a validade do reporte para 4 horas após o cadastro.
        const validadeAte = new Date(
            Date.now() + VALIDADE_REPORTE_HORAS * 60 * 60 * 1000
        ).toISOString();

        // Salva o relato como pendente, mas já visível no mapa.
        const { data: relato, error: erroBanco } = await supabaseAdmin
            .from('community_reports')
            .insert({
                lat: latitude,
                lng: longitude,
                tipo_incidente: categoria,
                descricao: descricao || null,
                foto_url: fotoUrl,
                foto_path: fotoPath,
                status_moderacao: 'pendente',
                ativo: true,
                validade_ate: validadeAte
            })
            .select(
                'id, created_at, status_moderacao, ativo, validade_ate, foto_url, foto_path'
            )
            .single();

        if (erroBanco) {
            throw new Error(
                `Falha ao salvar o relato: ${erroBanco.message}`
            );
        }

        return NextResponse.json(
            {
                sucesso: true,
                mensagem: 'Relato recebido e publicado no mapa.',
                relato
            },
            { status: 201 }
        );

    } catch (erro) {
        // Remove a foto se o upload ocorreu, mas o relato não foi salvo.
        if (caminhoFoto) {
            const { error: erroRemocao } = await supabaseAdmin
                .storage
                .from(BUCKET)
                .remove([caminhoFoto]);

            if (erroRemocao) {
                console.error(
                    'Erro ao remover foto não associada:',
                    erroRemocao.message
                );
            }
        }

        console.error('Erro na API de relatos:', erro);

        return NextResponse.json(
            { erro: 'Não foi possível registrar o relato.' },
            { status: 500 }
        );
    }
}
