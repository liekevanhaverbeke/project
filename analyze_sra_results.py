"""
Generates a clean, report-ready Excel workbook (`sra_analysis_results.xlsx`) from
the Monte Carlo Schedule Risk Analysis outputs (`sra_summary.csv` and
`sra_activity_metrics.csv`).

Key features:
  - Filters automatically to project instances that are feasible ('ok') under BOTH
    Strategy A and Strategy B for a fair 1-on-1 comparison under uncertainty.
  - Uses plain, readable column headers and short descriptions on every tab so
    insights can be lifted directly into your report.
  - Includes 4 structured tabs:
      1. Project_Comparison      (Executive summary + instance-by-instance 1-on-1)
      2. Task_Level_By_Class     (Sensitivity metrics across Uncertainty Classes 1-3)
      3. Critical_Path_Fallacy   (Tasks with positive slack that still cause delays)
      4. Buffer_Sizing_Analysis  (How much time buffer Strategy B saves)
  - Chart generation code is included at the bottom (commented out with `#` so
    you can enable it later when you are ready to export PNG figures).
"""

import os
import pandas as pd
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

# import matplotlib.pyplot as plt
# import numpy as np

BASE_DIR = os.path.dirname(os.path.abspath(__file__))


def load_both_feasible_data(
    summary_path='sra_summary.csv', activity_path='sra_activity_metrics.csv'
):
    """Loads SRA outputs and keeps only instances where BOTH A and B are feasible."""
    sum_df = pd.read_csv(os.path.join(BASE_DIR, summary_path))
    act_df = pd.read_csv(os.path.join(BASE_DIR, activity_path))

    total_instances = sum_df['instance'].nunique()
    ok_a = set(sum_df[(sum_df['strategy'] == 'A') & (sum_df['status'] == 'ok')]['instance'])
    ok_b = set(sum_df[(sum_df['strategy'] == 'B') & (sum_df['status'] == 'ok')]['instance'])
    both_ok = sorted(ok_a & ok_b)

    print(
        f'Loaded {total_instances} instances | '
        f'Feasible in A: {len(ok_a)} | Feasible in B: {len(ok_b)} | '
        f'Both A & B feasible (used here): {len(both_ok)}'
    )

    sum_both = sum_df[sum_df['instance'].isin(both_ok)].copy()
    act_both = act_df[act_df['instance'].isin(both_ok)].copy()
    return sum_both, act_both, both_ok


def build_report_tables(sum_both, act_both):
    """Builds the 4 readable DataFrames for the Excel workbook."""
    # -----------------------------------------------------------------------
    # 1. Paired Project-Level Table
    # -----------------------------------------------------------------------
    piv = sum_both.pivot(
        index='instance',
        columns='strategy',
        values=[
            'baseline_makespan',
            'mean_makespan',
            'std_makespan',
            'p90_makespan',
            'p95_makespan',
            'mean_secondary_worker_days',
        ],
    )
    piv.columns = [f'{metric}_{strat}' for metric, strat in piv.columns]
    piv = piv.reset_index()

    piv['Time_Saved_Days'] = (piv['mean_makespan_A'] - piv['mean_makespan_B']).round(2)
    piv['Time_Saved_Pct'] = (
        (piv['Time_Saved_Days'] / piv['mean_makespan_A']) * 100
    ).round(1)
    piv['Spread_Change_Pct'] = (
        ((piv['std_makespan_B'] - piv['std_makespan_A']) / piv['std_makespan_A']) * 100
    ).round(1)
    piv['P95_Saved_Days'] = (piv['p95_makespan_A'] - piv['p95_makespan_B']).round(2)

    # Executive summary rows (All both-feasible vs. Projects with active multi-skilling)
    active = piv[piv['mean_secondary_worker_days_B'] > 0]

    def make_exec_row(label, df):
        b_a = df['baseline_makespan_A'].mean()
        b_b = df['baseline_makespan_B'].mean()
        m_a = df['mean_makespan_A'].mean()
        m_b = df['mean_makespan_B'].mean()
        s_a = df['std_makespan_A'].mean()
        s_b = df['std_makespan_B'].mean()
        p90_a = df['p90_makespan_A'].mean()
        p90_b = df['p90_makespan_B'].mean()
        p95_a = df['p95_makespan_A'].mean()
        p95_b = df['p95_makespan_B'].mean()
        sec_b = df['mean_secondary_worker_days_B'].mean()

        return {
            'Project Group': label,
            'Projects (n)': len(df),
            'Planned Duration A (days)': round(b_a, 1),
            'Planned Duration B (days)': round(b_b, 1),
            'Simulated Avg Duration A (days)': round(m_a, 1),
            'Simulated Avg Duration B (days)': round(m_b, 1),
            'Avg Time Saved (days)': round(m_a - m_b, 1),
            'Avg Time Saved (%)': round(((m_a - m_b) / m_a) * 100, 1) if m_a else 0.0,
            'Schedule Spread SD A (days)': round(s_a, 2),
            'Schedule Spread SD B (days)': round(s_b, 2),
            'Spread Reduction (%)': round(((s_a - s_b) / s_a) * 100, 1) if s_a else 0.0,
            '90% Safe Deadline P90 A (days)': round(p90_a, 1),
            '90% Safe Deadline P90 B (days)': round(p90_b, 1),
            '95% Worst-Case P95 A (days)': round(p95_a, 1),
            '95% Worst-Case P95 B (days)': round(p95_b, 1),
            'P95 Buffer Saved (days)': round(p95_a - p95_b, 1),
            'Secondary Skill Usage B (worker-days)': round(sec_b, 1),
        }

    exec_summary_df = pd.DataFrame([
        make_exec_row('All Both-Feasible Projects', piv),
        make_exec_row('Projects with Active Multi-Skilling (B > 0)', active),
    ])

    paired_readable_df = piv.rename(columns={
        'instance': 'Project Instance',
        'baseline_makespan_A': 'Planned Duration A (days)',
        'baseline_makespan_B': 'Planned Duration B (days)',
        'mean_makespan_A': 'Simulated Avg A (days)',
        'mean_makespan_B': 'Simulated Avg B (days)',
        'Time_Saved_Days': 'Time Saved (days)',
        'Time_Saved_Pct': 'Time Saved (%)',
        'std_makespan_A': 'Spread SD A (days)',
        'std_makespan_B': 'Spread SD B (days)',
        'Spread_Change_Pct': 'Spread Change (%)',
        'p90_makespan_A': 'P90 A (days)',
        'p90_makespan_B': 'P90 B (days)',
        'p95_makespan_A': 'P95 A (days)',
        'p95_makespan_B': 'P95 B (days)',
        'P95_Saved_Days': 'P95 Saved (days)',
        'mean_secondary_worker_days_B': 'Secondary Worker-Days (B)',
    })[[
        'Project Instance',
        'Planned Duration A (days)',
        'Planned Duration B (days)',
        'Simulated Avg A (days)',
        'Simulated Avg B (days)',
        'Time Saved (days)',
        'Time Saved (%)',
        'Spread SD A (days)',
        'Spread SD B (days)',
        'Spread Change (%)',
        'P90 A (days)',
        'P90 B (days)',
        'P95 A (days)',
        'P95 B (days)',
        'P95 Saved (days)',
        'Secondary Worker-Days (B)',
    ]]

    # -----------------------------------------------------------------------
    # 2. Task-Level Comparison by Uncertainty Class
    # -----------------------------------------------------------------------
    class_labels = {
        1: 'Class 1: Low Risk (Single-skill, ample slack)',
        2: 'Class 2: Medium Risk (2-3 skills / moderate slack)',
        3: 'Class 3: High Risk (Scarce skill / critical chain)',
    }
    act_both['Risk Category'] = act_both['uncertainty_class'].map(class_labels)

    class_grouped = (
        act_both.groupby(['uncertainty_class', 'Risk Category'])
        .agg(
            Tasks=('activity', 'count'),
            Avg_Slack_Days=('static_float', 'mean'),
            RCI_A=('RCI_A', 'mean'),
            RCI_B=('RCI_B', 'mean'),
            RSI_A=('RSI_A', 'mean'),
            RSI_B=('RSI_B', 'mean'),
            RSSI_A=('RSSI_A', 'mean'),
            RSSI_B=('RSSI_B', 'mean'),
            CRIt_A=('CRIt_A', 'mean'),
            CRIt_B=('CRIt_B', 'mean'),
        )
        .reset_index()
    )
    class_grouped['Criticality Change (RCI B - A)'] = (
        class_grouped['RCI_B'] - class_grouped['RCI_A']
    )
    class_grouped['Sensitivity Change (RSSI B - A)'] = (
        class_grouped['RSSI_B'] - class_grouped['RSSI_A']
    )

    class_table_df = pd.DataFrame({
        'Risk Class': class_grouped['Risk Category'],
        'Number of Tasks': class_grouped['Tasks'],
        'Avg Static Slack (days)': class_grouped['Avg_Slack_Days'].round(1),
        'Criticality Prob. RCI — A': class_grouped['RCI_A'].round(3),
        'Criticality Prob. RCI — B': class_grouped['RCI_B'].round(3),
        'Criticality Shift (B - A)': class_grouped['Criticality Change (RCI B - A)'].round(3),
        'Significance Index RSI — A': class_grouped['RSI_A'].round(4),
        'Significance Index RSI — B': class_grouped['RSI_B'].round(4),
        'Schedule Sensitivity RSSI — A': class_grouped['RSSI_A'].round(3),
        'Schedule Sensitivity RSSI — B': class_grouped['RSSI_B'].round(3),
        'Sensitivity Shift (B - A)': class_grouped['Sensitivity Change (RSSI B - A)'].round(3),
        'Delay Correlation CRI(t) — A': class_grouped['CRIt_A'].round(3),
        'Delay Correlation CRI(t) — B': class_grouped['CRIt_B'].round(3),
    })

    # -----------------------------------------------------------------------
    # 3. Critical Path Fallacy (Hidden Bottleneck Tasks)
    # -----------------------------------------------------------------------
    cpf = act_both[(act_both['static_float'] > 0) & (act_both['RCI_A'] >= 0.75)].copy()
    cpf['RCI_Drop'] = cpf['RCI_A'] - cpf['RCI_B']
    cpf['RSSI_Drop'] = cpf['RSSI_A'] - cpf['RSSI_B']
    cpf = cpf.sort_values(['RCI_Drop', 'RSSI_Drop'], ascending=False)

    cpf_table_df = pd.DataFrame({
        'Project Instance': cpf['instance'],
        'Task ID': cpf['activity'],
        'Risk Class': cpf['Risk Category'],
        'Planned Duration (days)': cpf['baseline_duration'],
        'Static Slack on Paper (days)': cpf['static_float'],
        'Realized Criticality RCI — A': cpf['RCI_A'].round(3),
        'Realized Criticality RCI — B': cpf['RCI_B'].round(3),
        'Criticality Drop (A -> B)': cpf['RCI_Drop'].round(3),
        'Schedule Sensitivity RSSI — A': cpf['RSSI_A'].round(3),
        'Schedule Sensitivity RSSI — B': cpf['RSSI_B'].round(3),
        'Sensitivity Drop (A -> B)': cpf['RSSI_Drop'].round(3),
    })

    # -----------------------------------------------------------------------
    # 4. Strategic Buffer Sizing Analysis
    # -----------------------------------------------------------------------
    buf = piv.copy()
    buf['Expected_Overrun_A'] = buf['mean_makespan_A'] - buf['baseline_makespan_A']
    buf['Expected_Overrun_B'] = buf['mean_makespan_B'] - buf['baseline_makespan_B']
    buf['Total_P95_Buffer_A'] = buf['p95_makespan_A'] - buf['baseline_makespan_A']
    buf['Total_P95_Buffer_B'] = buf['p95_makespan_B'] - buf['baseline_makespan_B']
    buf['Buffer_Saved_Days'] = buf['Total_P95_Buffer_A'] - buf['Total_P95_Buffer_B']
    buf['Buffer_Saved_Pct'] = (
        (buf['Buffer_Saved_Days'] / buf['Total_P95_Buffer_A']) * 100
    ).round(1)

    buffer_table_df = pd.DataFrame({
        'Project Instance': buf['instance'],
        'Planned Duration A (days)': buf['baseline_makespan_A'],
        'Planned Duration B (days)': buf['baseline_makespan_B'],
        'Expected Delay Overrun A (days)': buf['Expected_Overrun_A'].round(1),
        'Expected Delay Overrun B (days)': buf['Expected_Overrun_B'].round(1),
        'Required 95% Buffer A (days)': buf['Total_P95_Buffer_A'].round(1),
        'Required 95% Buffer B (days)': buf['Total_P95_Buffer_B'].round(1),
        'Buffer Days Saved by B': buf['Buffer_Saved_Days'].round(1),
        'Buffer Reduction (%)': buf['Buffer_Saved_Pct'],
        'Secondary Worker-Days Used (B)': buf['mean_secondary_worker_days_B'].round(1),
    })

    return exec_summary_df, paired_readable_df, class_table_df, cpf_table_df, buffer_table_df


def style_worksheet(ws, title, subtitle, header_rows):
    """Applies clean, executive styling and auto-fits column widths."""
    header_fill = PatternFill(start_color='1F4E78', end_color='1F4E78', fill_type='solid')
    header_font = Font(color='FFFFFF', bold=True, size=10)
    title_font = Font(color='1F4E78', bold=True, size=13)
    subtitle_font = Font(color='595959', italic=True, size=9.5)
    thin_border = Border(
        bottom=Side(style='thin', color='D9D9D9'),
        top=Side(style='thin', color='D9D9D9'),
    )

    ws['A1'] = title
    ws['A1'].font = title_font
    ws['A2'] = subtitle
    ws['A2'].font = subtitle_font

    for r_idx in header_rows:
        for cell in ws[r_idx]:
            if cell.value is not None:
                cell.fill = header_fill
                cell.font = header_font
                cell.alignment = Alignment(horizontal='center', vertical='center', wrap_text=True)
        ws.row_dimensions[r_idx].height = 28

    for row in ws.iter_rows(min_row=min(header_rows) + 1, max_row=ws.max_row):
        if any(c.value is not None for c in row) and row[0].row not in header_rows:
            for cell in row:
                cell.border = thin_border
                if isinstance(cell.value, (int, float)):
                    cell.alignment = Alignment(horizontal='right', vertical='center')

    for col in ws.columns:
        col_letter = get_column_letter(col[0].column)
        max_len = 12
        for cell in col:
            if cell.row >= min(header_rows) and cell.value is not None:
                max_len = max(max_len, min(len(str(cell.value)) + 3, 36))
        ws.column_dimensions[col_letter].width = max_len


def export_excel(exec_df, paired_df, class_df, cpf_df, buffer_df):
    out_path = os.path.join(BASE_DIR, 'sra_analysis_results.xlsx')
    with pd.ExcelWriter(out_path, engine='openpyxl') as writer:
        # Sheet 1: Project-level comparison (Executive table on top, detailed rows below)
        exec_df.to_excel(writer, sheet_name='Project_Comparison', startrow=3, index=False)
        detail_start = 3 + len(exec_df) + 3
        paired_df.to_excel(
            writer, sheet_name='Project_Comparison', startrow=detail_start, index=False
        )

        # Sheet 2: Task-level by Uncertainty Class
        class_df.to_excel(writer, sheet_name='Task_Level_By_Class', startrow=3, index=False)

        # Sheet 3: Critical Path Fallacy
        cpf_df.to_excel(writer, sheet_name='Critical_Path_Fallacy', startrow=3, index=False)

        # Sheet 4: Strategic Buffer Sizing
        buffer_df.to_excel(writer, sheet_name='Buffer_Sizing_Analysis', startrow=3, index=False)

        wb = writer.book
        style_worksheet(
            wb['Project_Comparison'],
            '1. Project-Level Schedule Risk Comparison (Strategy A vs. Strategy B)',
            'Includes only project instances feasible under BOTH strategies (paired 1-on-1 comparison over 1,000 Monte Carlo runs).',
            header_rows=[4, detail_start + 1],
        )
        style_worksheet(
            wb['Task_Level_By_Class'],
            '2. Task-Level Sensitivity Metrics by Risk Class (Strategy A vs. Strategy B)',
            'Shows how often tasks become critical (RCI) and how strongly their delays push back the project (RSI, RSSI, CRI(t)).',
            header_rows=[4],
        )
        style_worksheet(
            wb['Critical_Path_Fallacy'],
            '3. Critical Path Fallacy: Tasks with Static Slack that Drive Project Delays',
            'Tasks with >0 days of deterministic slack that still appear on the realized critical path >=75% of the time under Strategy A.',
            header_rows=[4],
        )
        style_worksheet(
            wb['Buffer_Sizing_Analysis'],
            '4. Strategic Time Buffer Sizing (95% Confidence Protection)',
            'Compares the extra days needed above the baseline plan to reach a 95% on-time probability (P95 - Baseline).',
            header_rows=[4],
        )

    print(f'Saved formatted Excel report to: {out_path}')


# ===========================================================================
# OPTIONAL CHARTS (Uncomment this entire section later to generate 300 DPI PNGs)
# ===========================================================================
# def generate_report_charts(paired_df, class_df, act_both):
#     """Generates 4 publication-ready charts for the final report."""
#     plt.rcParams.update({
#         'font.size': 10,
#         'axes.spines.top': False,
#         'axes.spines.right': False,
#     })
#
#     # -----------------------------------------------------------------------
#     # Chart 1: Paired Mean Makespan (+/- 1 SD) & P95 Worst-Case (A vs. B)
#     # -----------------------------------------------------------------------
#     fig, ax = plt.subplots(figsize=(10, 5))
#     x = np.arange(len(paired_df))
#     width = 0.36
#     labels = [
#         name.replace('MSLIB_', '').replace('.msrcp', '')
#         for name in paired_df['Project Instance']
#     ]
#
#     ax.bar(
#         x - width / 2,
#         paired_df['Simulated Avg A (days)'],
#         width,
#         yerr=paired_df['Spread SD A (days)'],
#         capsize=3,
#         label='Strategy A (Single-Skilled)',
#         color='#4A6FE3',
#         alpha=0.9,
#     )
#     ax.bar(
#         x + width / 2,
#         paired_df['Simulated Avg B (days)'],
#         width,
#         yerr=paired_df['Spread SD B (days)'],
#         capsize=3,
#         label='Strategy B (Multi-Skilled)',
#         color='#2CA58D',
#         alpha=0.9,
#     )
#     ax.scatter(
#         x - width / 2,
#         paired_df['P95 A (days)'],
#         color='#1D2D50',
#         marker='_',
#         s=70,
#         zorder=4,
#         label='P95 Worst-Case',
#     )
#     ax.scatter(
#         x + width / 2,
#         paired_df['P95 B (days)'],
#         color='#1D2D50',
#         marker='_',
#         s=70,
#         zorder=4,
#     )
#
#     ax.set_ylabel('Project Makespan (days)')
#     ax.set_title('Monte Carlo SRA: Mean Makespan (±1 SD) & P95 — Strategy A vs. B')
#     ax.set_xticks(x)
#     ax.set_xticklabels(labels, rotation=35, ha='right')
#     ax.legend(frameon=False)
#     plt.tight_layout()
#     plt.savefig(os.path.join(BASE_DIR, 'fig1_makespan_and_p95.png'), dpi=300)
#     plt.close(fig)
#
#     # -----------------------------------------------------------------------
#     # Chart 2: Sensitivity Metrics by Uncertainty Class (Class 1, 2, 3)
#     # -----------------------------------------------------------------------
#     fig, axes = plt.subplots(1, 3, figsize=(12, 4.2))
#     metric_pairs = [
#         ('Criticality Prob. RCI — A', 'Criticality Prob. RCI — B', 'Criticality Index (RCI)'),
#         ('Schedule Sensitivity RSSI — A', 'Schedule Sensitivity RSSI — B', 'Schedule Sensitivity (RSSI)'),
#         ('Delay Correlation CRI(t) — A', 'Delay Correlation CRI(t) — B', 'Cruciality Index CRI(t)'),
#     ]
#     xc = np.arange(len(class_df))
#     w = 0.35
#
#     for ax, (col_a, col_b, title) in zip(axes, metric_pairs):
#         ax.bar(xc - w / 2, class_df[col_a], w, label='Strategy A', color='#4A6FE3')
#         ax.bar(xc + w / 2, class_df[col_b], w, label='Strategy B', color='#2CA58D')
#         ax.set_title(title)
#         ax.set_xticks(xc)
#         ax.set_xticklabels(['Class 1
#(Low)', 'Class 2
#(Medium)', 'Class 3
#(High)'])
#         ax.grid(axis='y', linestyle='--', alpha=0.3)
#
#     axes[0].legend(frameon=False)
#     plt.suptitle('Task Sensitivity Across Risk Classes (Both-Feasible Projects)', y=1.02)
#     plt.tight_layout()
#     plt.savefig(os.path.join(BASE_DIR, 'fig2_sensitivity_by_class.png'), dpi=300, bbox_inches='tight')
#     plt.close(fig)
#
#     # -----------------------------------------------------------------------
#     # Chart 3: Critical Path Fallacy (Static Slack vs. Realized RCI)
#     # -----------------------------------------------------------------------
#     fig, ax = plt.subplots(figsize=(7.5, 5))
#     ax.scatter(
#         act_both['static_float'],
#         act_both['RCI_A'],
#         alpha=0.55,
#         color='#4A6FE3',
#         label='Strategy A (Single-Skilled)',
#     )
#     ax.scatter(
#         act_both['static_float'],
#         act_both['RCI_B'],
#         alpha=0.55,
#         color='#2CA58D',
#         marker='^',
#         label='Strategy B (Multi-Skilled)',
#     )
#     ax.axhline(
#         0.75,
#         color='#D9534F',
#         linestyle='--',
#         linewidth=1,
#         label='High Criticality Threshold (RCI = 0.75)',
#     )
#
#     ax.set_xlabel('Deterministic Static Slack (days)')
#     ax.set_ylabel('Realized Criticality Index (RCI)')
#     ax.set_title('Bypassing the Critical Path Fallacy: Static Slack vs. Realized RCI')
#     ax.legend(frameon=False)
#     plt.tight_layout()
#     plt.savefig(os.path.join(BASE_DIR, 'fig3_critical_path_fallacy.png'), dpi=300)
#     plt.close(fig)
#
#     # -----------------------------------------------------------------------
#     # Chart 4: 45-Degree Parity Plot of P95 Worst-Case Makespan (A vs. B)
#     # -----------------------------------------------------------------------
#     fig, ax = plt.subplots(figsize=(6, 6))
#     p95_a = paired_df['P95 A (days)']
#     p95_b = paired_df['P95 B (days)']
#     lim_min = min(p95_a.min(), p95_b.min()) * 0.95
#     lim_max = max(p95_a.max(), p95_b.max()) * 1.05
#
#     ax.plot([lim_min, lim_max], [lim_min, lim_max], 'k--', alpha=0.5, label='Equal Risk (A = B)')
#     ax.scatter(p95_a, p95_b, color='#2CA58D', s=55, alpha=0.85, edgecolor='white')
#     ax.set_xlim(lim_min, lim_max)
#     ax.set_ylim(lim_min, lim_max)
#     ax.set_xlabel('P95 Makespan under Strategy A (days)')
#     ax.set_ylabel('P95 Makespan under Strategy B (days)')
#     ax.set_title('Worst-Case (P95) Schedule Risk: Strategy A vs. Strategy B')
#     ax.legend(frameon=False)
#     plt.tight_layout()
#     plt.savefig(os.path.join(BASE_DIR, 'fig4_p95_parity_plot.png'), dpi=300)
#     plt.close(fig)
#
#     print('Saved all 4 report figures (300 DPI).')


if __name__ == '__main__':
    sum_both, act_both, _ = load_both_feasible_data()
    exec_df, paired_df, class_df, cpf_df, buffer_df = build_report_tables(sum_both, act_both)
    export_excel(exec_df, paired_df, class_df, cpf_df, buffer_df)

    # Uncomment the line below later when you want to generate the PNG charts:
    # generate_report_charts(paired_df, class_df, act_both)
