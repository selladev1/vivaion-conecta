/**
 * Present FastAPI validation errors without serializing submitted values or context.
 * @param {unknown} payload
 * @param {string} fallback
 * @returns {string}
 */
export function apiErrorMessage(payload, fallback) {
  if (!payload || typeof payload !== 'object' || !('detail' in payload)) return fallback;
  const detail = payload.detail;
  if (typeof detail === 'string' && detail.trim()) return detail;
  if (!Array.isArray(detail)) return fallback;
  /** @type {Record<string, string>} */
  const fields = {
    email: 'E-mail', password: 'Senha', cpf: 'CPF', full_name: 'Nome completo',
    phone: 'Telefone', display_name: 'Nome profissional', headline: 'Apresentação',
    city: 'Cidade', state: 'Estado', profession_code: 'Profissão', about: 'Sobre seu trabalho',
    education: 'Formação', experience: 'Experiência', modes: 'Modalidades',
    audiences: 'Públicos atendidos', topics: 'Temas', registry_name: 'Conselho ou órgão',
    registry_number: 'Registro profissional', registry_state: 'UF do registro',
    public_contact_whatsapp: 'WhatsApp', public_contact_consent: 'Autorização de contato',
    privacy_consent: 'Privacidade', stars: 'Nota', holder_name: 'Nome do titular',
    reason: 'Justificativa'
  };
  /** @type {Record<string, string>} */
  const messages = {
    missing: 'preencha este campo.', string_too_short: 'o texto está muito curto.',
    string_too_long: 'o texto excede o limite permitido.', string_pattern_mismatch: 'confira o formato informado.',
    int_parsing: 'informe um número inteiro.', int_type: 'informe um número inteiro.',
    greater_than_equal: 'o valor está abaixo do mínimo permitido.',
    less_than_equal: 'o valor excede o limite permitido.',
    bool_type: 'confira a opção selecionada.', list_type: 'confira as opções selecionadas.',
    too_long: 'há opções demais selecionadas.', extra_forbidden: 'este campo não é aceito.'
  };
  const errors = detail.slice(0, 5).map((entry) => {
    if (!entry || typeof entry !== 'object') return '';
    /** @type {unknown[]} */
    const loc = Array.isArray(entry.loc) ? entry.loc : [];
    const field = loc.find((part) => typeof part === 'string' && part in fields);
    const label = typeof field === 'string' ? fields[field] : 'Dados informados';
    // Validation type and field names are enough to explain a correction. Never echo input/ctx.
    const message = messages[entry.type] ?? 'confira o valor informado.';
    return `${label}: ${message}`;
  }).filter(Boolean);
  return [...new Set(errors)].join(' ') || fallback;
}
