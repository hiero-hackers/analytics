import { fireEvent, render, screen } from '@testing-library/react';
import { describe, expect, it } from 'vitest';
import type { Manifest, TableDoc } from '../api';
import { SectionTable } from '../components/SectionTable';

const rows = [
  ...Array.from({ length: 1500 }, (_, i) => ({ name: `alpha-${i}` })),
  ...Array.from({ length: 60 }, (_, i) => ({ name: `beta-${i}` })),
];

const doc = {
  id: 'big',
  title: 'Big table',
  columns: [{ key: 'name', label: 'Name' }],
  rows,
} as unknown as TableDoc;

describe('SectionTable badge', () => {
  it('separates thousands, with and without a filter', () => {
    render(<SectionTable doc={doc} provenance={{} as Manifest['provenance']} />);
    expect(screen.getAllByText('1,560 rows')).toHaveLength(2); // badge and toolbar

    fireEvent.change(screen.getByRole('textbox', { name: 'Filter rows' }), {
      target: { value: 'alpha' },
    });
    expect(screen.getByText('1,500 of 1,560')).toBeInTheDocument();
  });
});
