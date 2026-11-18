import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, fireEvent, waitFor, within } from '@testing-library/react';
import GoldenDataset from '../components/GoldenDataset';
import type { GoldenDatasetView } from '../types';

vi.mock('../api', () => {
  class ApiError extends Error {
    details?: { problems?: string[] };
    constructor(message: string, details?: { problems?: string[] }) {
      super(message);
      this.details = details;
    }
  }
  return {
    ApiError,
    getGoldenDataset: vi.fn(),
    uploadGoldenDataset: vi.fn(),
    deleteGoldenDataset: vi.fn(),
    runEvaluation: vi.fn(),
  };
});

import { ApiError, getGoldenDataset, uploadGoldenDataset, deleteGoldenDataset, runEvaluation } from '../api';

const EMPTY: GoldenDatasetView = {
  useCaseId: 'hr-assistant', evaluable: true, notEvaluableReason: null, dataset: null, lastEvaluation: null,
  maxQuestions: 50, maxUploadBytes: 1024 * 1024,
};
const WITH_DATASET: GoldenDatasetView = {
  ...EMPTY,
  dataset: {
    count: 2, uploadedAt: '2026-11-18T10:00:00+00:00', uploadedBy: 'admin@example.com',
    questions: [
      { question: 'How many days of leave?', ground_truth: '25 days.' },
      { question: 'When does the canteen open?' },
    ],
  },
  lastEvaluation: {
    status: 'completed', evaluatedAt: '2026-11-18T02:05:00+00:00', model: 'eu.anthropic.claude-sonnet-4-6',
    judgeModel: 'eu.anthropic.claude-haiku-4-5', ragasScores: { faithfulness: 0.6, answer_relevancy: 0.62, context_precision: 1 },
    thresholds: { faithfulness: 0.75, answer_relevancy: 0.45, context_precision: 0.65, context_recall: 0.65 },
  },
};

function jsonl(name = 'golden.jsonl', size = 100): File {
  const f = new File(['{}'], name);
  Object.defineProperty(f, 'size', { value: size });
  return f;
}

describe('GoldenDataset', () => {
  const showToast = vi.fn();

  beforeEach(() => {
    vi.clearAllMocks();
    vi.spyOn(window, 'confirm').mockReturnValue(true);
  });

  function show() {
    return render(<GoldenDataset useCaseId="hr-assistant" showToast={showToast} />);
  }

  it('says when there is no dataset and offers an upload', async () => {
    vi.mocked(getGoldenDataset).mockResolvedValue(EMPTY);
    show();
    expect(await screen.findByText(/No golden dataset/)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Upload dataset' })).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Run evaluation now' })).not.toBeInTheDocument();
  });

  it('shows the questions, who uploaded them, and the last scores against their thresholds', async () => {
    vi.mocked(getGoldenDataset).mockResolvedValue(WITH_DATASET);
    show();
    expect(await screen.findByText(/2 questions, uploaded .* by admin@example.com/)).toBeInTheDocument();
    expect(screen.getByText('How many days of leave?')).toBeInTheDocument();
    expect(screen.getByText(/None: context recall/)).toBeInTheDocument();
    const faithfulness = screen.getByText('Faithfulness').closest('tr')!;
    expect(within(faithfulness).getByText('0.60')).toHaveClass('score--low');
    expect(within(faithfulness).getByText('0.75')).toBeInTheDocument();
    expect(within(screen.getByText('Context recall').closest('tr')!).getByText('Not scored')).toBeInTheDocument();
  });

  it('shows a failed evaluation', async () => {
    vi.mocked(getGoldenDataset).mockResolvedValue({
      ...WITH_DATASET, lastEvaluation: { status: 'failed', error: 'hr-assistant answered none of its 2 golden questions' },
    });
    show();
    expect(await screen.findByText(/failed: hr-assistant answered none/)).toBeInTheDocument();
  });

  it('uploads a file and shows the warnings', async () => {
    vi.mocked(getGoldenDataset).mockResolvedValue(EMPTY);
    vi.mocked(uploadGoldenDataset).mockResolvedValue({ count: 2, warnings: ['1 question(s) have no ground_truth (line 2)'] });
    show();
    await screen.findByText(/No golden dataset/);
    fireEvent.change(screen.getByLabelText('Golden dataset file'), { target: { files: [jsonl()] } });
    await waitFor(() => expect(uploadGoldenDataset).toHaveBeenCalledWith('hr-assistant', expect.any(File)));
    expect(await screen.findByText(/no ground_truth \(line 2\)/)).toBeInTheDocument();
    expect(showToast).toHaveBeenCalledWith('Golden dataset saved: 2 questions.', 'success');
  });

  it('lists a refused file\'s problems by line', async () => {
    vi.mocked(getGoldenDataset).mockResolvedValue(WITH_DATASET);
    vi.mocked(uploadGoldenDataset).mockRejectedValue(
      new ApiError('400: The golden dataset wasn\'t saved: 2 problem(s)',
        { problems: ["line 2: isn't valid JSON", 'line 3: unknown field groundTruth'] }));
    show();
    await screen.findByText('How many days of leave?');
    fireEvent.change(screen.getByLabelText('Golden dataset file'), { target: { files: [jsonl()] } });
    const alert = await screen.findByRole('alert');
    expect(within(alert).getByText("line 2: isn't valid JSON")).toBeInTheDocument();
    expect(within(alert).getByText(/the dataset is unchanged/)).toBeInTheDocument();
  });

  it('refuses a file that isn\'t .jsonl without uploading it', async () => {
    vi.mocked(getGoldenDataset).mockResolvedValue(EMPTY);
    show();
    await screen.findByText(/No golden dataset/);
    fireEvent.change(screen.getByLabelText('Golden dataset file'), { target: { files: [jsonl('questions.csv')] } });
    expect(await screen.findByText(/Choose a .jsonl file/)).toBeInTheDocument();
    expect(uploadGoldenDataset).not.toHaveBeenCalled();
  });

  it('runs the evaluation now and deletes the dataset', async () => {
    vi.mocked(getGoldenDataset).mockResolvedValue(WITH_DATASET);
    vi.mocked(runEvaluation).mockResolvedValue({});
    vi.mocked(deleteGoldenDataset).mockResolvedValue({});
    show();
    fireEvent.click(await screen.findByRole('button', { name: 'Run evaluation now' }));
    await waitFor(() => expect(runEvaluation).toHaveBeenCalledWith('hr-assistant'));
    fireEvent.click(screen.getByRole('button', { name: 'Delete dataset' }));
    await waitFor(() => expect(deleteGoldenDataset).toHaveBeenCalledWith('hr-assistant'));
  });

  it('explains why an agent use case takes no dataset', async () => {
    vi.mocked(getGoldenDataset).mockResolvedValue({
      ...EMPTY, evaluable: false, notEvaluableReason: "strands use cases aren't evaluated yet",
    });
    show();
    expect(await screen.findByText("strands use cases aren't evaluated yet")).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Upload dataset' })).not.toBeInTheDocument();
  });
});
