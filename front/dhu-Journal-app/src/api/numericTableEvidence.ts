type TableConfiguration = { column: number; header: string; value: string; role: 'model' | 'experiment' }[]
export interface NumericTableComparison {
  conclusion_scope?: { headings: string[]; status: 'checked' | 'not_found' | 'partial'; recognized: number; matched: number }
  summary: { tables: number; matched: number; exact_match?: number; rounded_match?: number
    near_mismatch?: number; numeric_mismatch: number; unlinked_cells: number }
  findings: { table: number; row: number; column: number; group: string; header: string; section: string
    subtask_evidence?: string; claim_offset?: number; inherited_unit?: string
    conclusion_binding?: { model: string; condition: string; caption: string; aggregation: string }
    cell_metric?: { label: string; start: number; value: string; value_start: number; end: number
      text: string; header: string; caption?: string; row_subject: string; record: string; model_basis: string }
    dataset?: string; dataset_column?: number; change_basis?: 'relative' | 'points'; configuration?: TableConfiguration
    baseline_comparison?: { group: string; row: number; column: number; cell: string; derived: number
      formula: string; calculation_unit: string; direction: 'increase' | 'decrease'; claim_offset: number
      scale_note?: string; configuration?: TableConfiguration
      reporting_precision?: { places: number; mode: 'half_up'; rounded_value: string } }
    claim_source?: { kind: 'conclusion'; heading: string; line: number; start: number; end: number; value: string; evidence: string }
    cell: string; abstract_value?: string; abstract_evidence?: string; status: string; label: string; diff: number; diff_unit: string }[]
  notices: string[]
}
