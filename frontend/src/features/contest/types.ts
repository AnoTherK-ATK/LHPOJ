export interface Problem {
    id: number
    code: string
    name: string
    label: string
    points: number
    url: string
    is_pretested: boolean
}

export interface Person {
    username: string
    display_name: string
    name: string
    css_class: string
    url: string
    organization: { short_name: string; url: string } | null
}

export interface Entry {
    points: number
    time?: number
    tries?: number
    penalty?: number
    bonus?: number
    pending?: number
    is_frozen?: boolean
}

export interface Row {
    id: number
    user: Person
    rank: number | string
    score: number
    cumtime: number
    tiebreaker: number
    format_data: Record<string, Entry>
    virtual: number
    is_disqualified: boolean
    ghost?: boolean
}

export interface Snapshot {
    contest: {
        key: string
        format: string
        format_config?: { cumtime?: boolean; last_score_altering?: boolean }
        can_edit: boolean
        disqualify_url?: string
        is_frozen: boolean
        freeze_at: string | null
        points_precision: number
        replay_url?: string
        replay_duration?: number
        ended: boolean
        has_ghosts: boolean
        url_templates?: { problem_submissions: string; all_submissions: string } | null
    }
    problems: Problem[]
    participations?: Row[]
    own?: object
    own_row?: Row
}

export interface ReplayData {
    start: number
    duration: number
    frozen: number
    problems: number[]
    participations: Array<Pick<Row, 'id' | 'user' | 'is_disqualified' | 'virtual' | 'ghost'>>
    subs: [number, number, number, number][]
}

export type Labels = Record<string, string | undefined>
