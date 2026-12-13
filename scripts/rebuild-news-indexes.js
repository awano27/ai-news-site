#!/usr/bin/env node

const fs = require('fs');
const path = require('path');
const crypto = require('crypto');

const NEWS_DIR = path.join(__dirname, '../public-pages/news');
const ARCHIVE_INDEX = path.join(NEWS_DIR, 'archive_index.json');
const DAILY_INDEX = path.join(NEWS_DIR, 'daily_index.json');
const VERSION_FILE = path.join(NEWS_DIR, 'version.json');
const DAILY_LATEST_FILE = path.join(NEWS_DIR, 'daily_latest.json');

function readJson(filePath) {
  return JSON.parse(fs.readFileSync(filePath, 'utf8'));
}

function getCount(data) {
  // Count the payload, not stale metadata that can advertise empty snapshots.
  if (Array.isArray(data.items)) return data.items.length;
  if (Array.isArray(data.articles)) return data.articles.length;
  return 0;
}

function getDateFromName(name) {
  const match = name.match(/^(\d{4}-\d{2}-\d{2})(?:_daily)?\.json$/);
  return match ? match[1] : null;
}

function effectiveDailyDate(data, fallbackDate) {
  const sourceDate = data?.metadata?.source_date;
  if (/^\d{4}-\d{2}-\d{2}$/.test(sourceDate || '')) return sourceDate;

  const articles = Array.isArray(data?.articles) ? data.articles : [];
  const publishedDates = articles
    .map((article) => String(article?.published_at || '').slice(0, 10))
    .filter((date) => /^\d{4}-\d{2}-\d{2}$/.test(date))
    .sort((a, b) => b.localeCompare(a));

  return publishedDates[0] || fallbackDate;
}

function buildIndexes() {
  const files = fs.readdirSync(NEWS_DIR).filter(getDateFromName).sort();
  const contentHash = crypto.createHash('sha256');

  const archiveEntriesByDate = new Map();
  const dailyEntriesByDate = new Map();
  let newestDaily = null;

  for (const name of files) {
    const date = getDateFromName(name);

    const filePath = path.join(NEWS_DIR, name);
    let data;
    try {
      data = readJson(filePath);
    } catch (error) {
      console.error(`Failed to read ${name}: ${error.message}`);
      continue;
    }

    const count = getCount(data);
    if (count === 0) {
      console.warn(`Skipping empty news snapshot: ${name}`);
      continue;
    }
    // Include edits to older, same-count snapshots even when the newest
    // document and the number of articles in the archive are unchanged.
    contentHash.update(name).update('\0').update(JSON.stringify(data)).update('\0');
    const isDaily = name.endsWith('_daily.json');
    const entryDate = isDaily ? effectiveDailyDate(data, date) : date;
    const entry = { date: entryDate, file: name, count };
    if (isDaily && entryDate !== date) {
      entry.snapshot_date = date;
    }

    const existingArchiveEntry = archiveEntriesByDate.get(entryDate);
    if (
      !existingArchiveEntry ||
      (isDaily && !existingArchiveEntry.file.endsWith('_daily.json')) ||
      (isDaily === existingArchiveEntry.file.endsWith('_daily.json') && name.localeCompare(existingArchiveEntry.file) < 0)
    ) {
      archiveEntriesByDate.set(entryDate, entry);
    }

    // Date-named snapshots (YYYY-MM-DD.json) also feed the daily index so
    // downstream consumers keep getting current data after the *_daily.json
    // extraction pipeline stopped (last file: 2026-03-20). A *_daily.json
    // file still wins over a date-named file for the same date because it
    // carries the richer multi-article payload.
    const dailyEntry = {
      date: entryDate,
      file: name,
      count,
      snapshot_date: entryDate !== date ? date : undefined,
      extracted_at: data?.metadata?.extracted_at || data?.extracted_at || '',
      source_date: data?.metadata?.source_date || '',
      source: data?.metadata?.source || data?.source || '',
    };
    const existingDailyEntry = dailyEntriesByDate.get(entryDate);
    const existingIsDaily = existingDailyEntry ? existingDailyEntry.file.endsWith('_daily.json') : false;
    if (
      !existingDailyEntry ||
      (isDaily && !existingIsDaily) ||
      (isDaily === existingIsDaily && name.localeCompare(existingDailyEntry.file) < 0)
    ) {
      dailyEntriesByDate.set(entryDate, dailyEntry);
    }

    if (
      !newestDaily ||
      entryDate > newestDaily.date ||
      (entryDate === newestDaily.date && isDaily && !newestDaily.isDaily)
    ) {
      newestDaily = { date: entryDate, data, isDaily };
    }
  }

  const archiveEntries = Array.from(archiveEntriesByDate.values()).sort((a, b) => {
    if (a.date !== b.date) return b.date.localeCompare(a.date);
    return a.file.localeCompare(b.file);
  });
  const dailyEntries = Array.from(dailyEntriesByDate.values()).sort((a, b) => b.date.localeCompare(a.date));

  fs.writeFileSync(ARCHIVE_INDEX, JSON.stringify(archiveEntries, null, 2), 'utf8');
  fs.writeFileSync(DAILY_INDEX, JSON.stringify(dailyEntries, null, 2), 'utf8');

  if (newestDaily) {
    fs.writeFileSync(DAILY_LATEST_FILE, JSON.stringify(newestDaily.data, null, 2), 'utf8');
  }

  const sha = contentHash.digest('hex').slice(0, 8);
  let previous;
  if (fs.existsSync(VERSION_FILE)) {
    try { previous = readJson(VERSION_FILE); }
    catch (error) { if (!(error instanceof SyntaxError)) throw error; }
  }
  const unchanged = previous?.sha === sha && previous.version === previous.updated &&
    Number.isFinite(Date.parse(previous.updated)) && previous.total_entries === archiveEntries.length &&
    previous.daily_entries === dailyEntries.length;
  const iso = unchanged ? previous.version : new Date().toISOString();
  const version = {
    version: iso,
    sha,
    updated: iso,
    total_entries: archiveEntries.length,
    daily_entries: dailyEntries.length,
  };
  if (!unchanged) fs.writeFileSync(VERSION_FILE, JSON.stringify(version, null, 2), 'utf8');

  console.log(`Rebuilt archive_index.json (${archiveEntries.length} entries)`);
  console.log(`Rebuilt daily_index.json (${dailyEntries.length} entries)`);
  if (newestDaily) {
    console.log(`Updated daily_latest.json (${newestDaily.date})`);
  }
}

buildIndexes();
