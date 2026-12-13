/// <reference types="node" />

import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'

export const seedRangeSummaryFixture: unknown = JSON.parse(
  readFileSync(
    resolve(process.cwd(), 'public/research-results/experiment-seeds-100-219.json'),
    'utf-8',
  ),
) as unknown
