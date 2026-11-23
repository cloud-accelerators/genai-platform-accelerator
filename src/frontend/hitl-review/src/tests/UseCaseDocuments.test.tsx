import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { render, screen, fireEvent, waitFor, within, act } from '@testing-library/react';
import UseCaseDocuments from '../components/UseCaseDocuments';
import type { DocumentPage, ReviewedAnswerPage } from '../types';

vi.mock('../api', () => ({
  listDocuments: vi.fn(),
  uploadDocument: vi.fn(),
  deleteDocument: vi.fn(),
  listReviewedAnswers: vi.fn(),
  deleteReviewedAnswer: vi.fn(),
  // A use case on its own index unless a test says otherwise
  getUseCase: vi.fn().mockResolvedValue({ useCaseId: 'hr-assistant', runtime: 'simple-rag' }),
  // The golden dataset section has its own tests (GoldenDataset.test.tsx)
  getGoldenDataset: vi.fn().mockResolvedValue({
    useCaseId: 'hr-assistant', evaluable: true, notEvaluableReason: null, dataset: null, lastEvaluation: null,
    maxQuestions: 50, maxUploadBytes: 1048576,
  }),
  uploadGoldenDataset: vi.fn(),
  deleteGoldenDataset: vi.fn(),
  runEvaluation: vi.fn(),
  ApiError: class ApiError extends Error {},
}));

import {
  listDocuments, uploadDocument, deleteDocument, listReviewedAnswers, deleteReviewedAnswer, getUseCase,
} from '../api';

const TYPES = ['pdf', 'docx', 'html', 'htm', 'csv', 'txt', 'md'];

function docsPage(documents: DocumentPage['documents'], nextToken: string | null = null): DocumentPage {
  return { documents, nextToken, fileTypes: TYPES, maxUploadBytes: 50 * 1024 * 1024 };
}

const POLICY = {
  name: 'leave-policy.pdf', size: 2048, uploadedAt: '2026-11-17T10:00:00+00:00', status: 'COMPLETE' as const,
  chunksIndexed: 12, completedAt: '2026-11-17T10:01:00+00:00', errorMessage: null, uploadedBy: 'ana@example.com',
};
const BROKEN = {
  name: 'broken.docx', size: 10, uploadedAt: '2026-11-17T10:00:00+00:00', status: 'FAILED' as const,
  chunksIndexed: null, errorMessage: 'DOCX extraction failed: not a zip file',
};
const ANSWERS: ReviewedAnswerPage = {
  corrections: [{ reviewId: 'r1', question: 'How many days of leave?', answer: '28 days.', reviewedAt: '2026-11-16T09:00:00' }],
  nextToken: null,
};

function file(name: string, size = 100): File {
  const f = new File(['x'], name);
  Object.defineProperty(f, 'size', { value: size });
  return f;
}

describe('UseCaseDocuments', () => {
  const showToast = vi.fn();

  beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(listDocuments).mockResolvedValue(docsPage([POLICY, BROKEN]));
    vi.mocked(listReviewedAnswers).mockResolvedValue(ANSWERS);
    vi.spyOn(window, 'confirm').mockReturnValue(true);
  });

  afterEach(() => vi.useRealTimers());

  function show() {
    return render(<UseCaseDocuments useCaseId="hr-assistant" onBack={vi.fn()} showToast={showToast} />);
  }

  it('lists documents with their status, and why one failed', async () => {
    show();
    const row = (await screen.findByText('leave-policy.pdf')).closest('tr')!;
    expect(within(row).getByText('Indexed')).toBeInTheDocument();
    expect(within(row).getByText('12')).toBeInTheDocument();
    expect(within(row).getByText('2 KB')).toBeInTheDocument();
    expect(within(row).getByText('ana@example.com')).toBeInTheDocument();
    const broken = screen.getByText('broken.docx').closest('tr')!;
    expect(within(broken).getByText('Failed')).toBeInTheDocument();
    expect(within(broken).getByText('DOCX extraction failed: not a zip file')).toBeInTheDocument();
    expect(screen.getByText(/Upload \.pdf, \.docx, \.html, \.htm, \.csv, \.txt, \.md files of up to 50\.0 MB/))
      .toBeInTheDocument();
  });

  it('offers only the file types the use case reads', async () => {
    show();
    await screen.findByText('leave-policy.pdf');
    expect(screen.getByLabelText('Files to upload')).toHaveAttribute('accept', '.pdf,.docx,.html,.htm,.csv,.txt,.md');
  });

  it('uploads files and lists them', async () => {
    vi.mocked(uploadDocument).mockResolvedValue({} as never);
    show();
    await screen.findByText('leave-policy.pdf');
    fireEvent.change(screen.getByLabelText('Files to upload'), {
      target: { files: [file('rota.csv'), file('guide.html')] },
    });
    await waitFor(() => expect(uploadDocument).toHaveBeenCalledTimes(2));
    expect(vi.mocked(uploadDocument).mock.calls.map(c => c[1].name)).toEqual(['rota.csv', 'guide.html']);
    await waitFor(() => expect(showToast).toHaveBeenCalledWith(
      'Uploaded 2 files. Indexing starts in a few seconds.', 'success'));
    expect(listDocuments).toHaveBeenCalledTimes(2);
  });

  it('refuses files of other types, or too big, before uploading', async () => {
    show();
    await screen.findByText('leave-policy.pdf');
    fireEvent.change(screen.getByLabelText('Files to upload'), {
      target: { files: [file('budget.xlsx'), file('huge.pdf', 60 * 1024 * 1024)] },
    });
    expect(showToast).toHaveBeenCalledWith(expect.stringContaining("budget.xlsx: this use case's documents can be"), 'error');
    expect(showToast).toHaveBeenCalledWith(expect.stringContaining('huge.pdf: files can be up to 50.0 MB'), 'error');
    expect(uploadDocument).not.toHaveBeenCalled();
  });

  it('asks before replacing a document of the same name', async () => {
    vi.mocked(window.confirm).mockReturnValue(false);
    show();
    await screen.findByText('leave-policy.pdf');
    fireEvent.change(screen.getByLabelText('Files to upload'), { target: { files: [file('leave-policy.pdf')] } });
    expect(window.confirm).toHaveBeenCalledWith(expect.stringContaining('Replace leave-policy.pdf?'));
    expect(uploadDocument).not.toHaveBeenCalled();
  });

  it('deletes a document after asking', async () => {
    vi.mocked(deleteDocument).mockResolvedValue({});
    show();
    fireEvent.click(await screen.findByLabelText('Delete leave-policy.pdf'));
    await waitFor(() => expect(deleteDocument).toHaveBeenCalledWith('hr-assistant', 'leave-policy.pdf'));
    await waitFor(() => expect(screen.queryByText('leave-policy.pdf')).not.toBeInTheDocument());
  });

  it('refreshes while a document is being indexed', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    vi.mocked(listDocuments)
      .mockResolvedValueOnce(docsPage([{ ...POLICY, status: 'PROCESSING', chunksIndexed: null }]))
      .mockResolvedValue(docsPage([POLICY]));
    show();
    expect(await screen.findByText('Indexing')).toBeInTheDocument();
    await act(async () => { vi.advanceTimersByTime(5000); });
    expect(await screen.findByText('Indexed')).toBeInTheDocument();
  });

  it('shows more documents on request', async () => {
    vi.mocked(listDocuments)
      .mockResolvedValueOnce(docsPage([POLICY], 'next-1'))
      .mockResolvedValueOnce(docsPage([BROKEN]));
    show();
    fireEvent.click(await screen.findByText('Show more documents'));
    expect(await screen.findByText('broken.docx')).toBeInTheDocument();
    expect(listDocuments).toHaveBeenLastCalledWith('hr-assistant', 'next-1');
    expect(screen.queryByText('Show more documents')).not.toBeInTheDocument();
  });

  it('lists reviewed answers and removes one after asking', async () => {
    vi.mocked(deleteReviewedAnswer).mockResolvedValue({});
    show();
    expect(await screen.findByText('How many days of leave?')).toBeInTheDocument();
    expect(screen.getByText('28 days.')).toBeInTheDocument();
    fireEvent.click(screen.getByLabelText('Remove the reviewed answer to How many days of leave?'));
    await waitFor(() => expect(deleteReviewedAnswer).toHaveBeenCalledWith('hr-assistant', 'r1'));
    expect(await screen.findByText('No reviewed answers.')).toBeInTheDocument();
  });

  it('says why the documents could not be loaded', async () => {
    vi.mocked(listDocuments).mockRejectedValue(new Error('404: Use case not found'));
    show();
    expect(await screen.findByRole('alert')).toHaveTextContent('404: Use case not found');
  });
});


describe('UseCaseDocuments: a shared index', () => {
  beforeEach(() => {
    vi.mocked(listDocuments).mockResolvedValue(docsPage([]));
    vi.mocked(listReviewedAnswers).mockResolvedValue({ corrections: [], nextToken: null });
  });

  it('says which other use cases search the same index', async () => {
    vi.mocked(getUseCase).mockResolvedValueOnce({
      useCaseId: 'hr-quick-answers', runtime: 'simple-rag', knowledgeIndexName: 'hr-assistant',
      indexSharedWith: ['hr-assistant', 'hr-policy-agent'] });
    render(<UseCaseDocuments useCaseId="hr-quick-answers" onBack={vi.fn()} showToast={vi.fn()} />);
    const note = await screen.findByRole('note');
    expect(note).toHaveTextContent('searches the hr-assistant index, which hr-assistant, hr-policy-agent search too');
    // Tagged at the top, so it shows before reading the note
    // Says it's shared; which index, and who else searches it, on hover
    const tag = screen.getByText('Shared index');
    expect(tag).toHaveAttribute('title', 'The hr-assistant index, also searched by hr-assistant, hr-policy-agent');
  });

  it('says nothing for a use case on its own index', async () => {
    render(<UseCaseDocuments useCaseId="hr-assistant" onBack={vi.fn()} showToast={vi.fn()} />);
    await screen.findByText(/No documents yet/);
    expect(screen.queryByText(/index, which/)).not.toBeInTheDocument();
    expect(screen.queryByText('Shared index')).not.toBeInTheDocument();
  });
});
