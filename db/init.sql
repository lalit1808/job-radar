CREATE DATABASE jobradar;
\connect jobradar

CREATE EXTENSION IF NOT EXISTS vector;

CREATE TABLE IF NOT EXISTS jobs (
    job_id TEXT PRIMARY KEY,
    short_id TEXT UNIQUE NOT NULL,
    source TEXT NOT NULL,
    title TEXT,
    company TEXT,
    location TEXT,
    country_priority INT,
    url TEXT,
    tags TEXT,
    posted_at DATE,
    description TEXT,
    first_seen_at TIMESTAMPTZ DEFAULT NOW(),
    last_seen_at TIMESTAMPTZ DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS scores (
    job_id TEXT REFERENCES jobs(job_id),
    prompt_version TEXT NOT NULL,
    model TEXT NOT NULL,
    scored_at TIMESTAMPTZ DEFAULT NOW(),
    fit_score INT,
    verdict TEXT,
    recommended_cv TEXT,
    cv_reason TEXT,
    role_family TEXT,
    transferable_fit TEXT,
    location_fit TEXT,
    language_required TEXT,
    visa_signal TEXT,
    matched_skills TEXT,
    gaps TEXT,
    reason TEXT,
    PRIMARY KEY (job_id, prompt_version)
);

CREATE TABLE IF NOT EXISTS alerts (
    job_id TEXT REFERENCES jobs(job_id),
    sent_at TIMESTAMPTZ DEFAULT NOW(),
    PRIMARY KEY (job_id)
);

CREATE TABLE IF NOT EXISTS actions (
    id SERIAL PRIMARY KEY,
    job_id TEXT REFERENCES jobs(job_id),
    action TEXT NOT NULL,
    acted_at TIMESTAMPTZ DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS runs (
    run_id SERIAL PRIMARY KEY,
    started_at TIMESTAMPTZ DEFAULT NOW(),
    finished_at TIMESTAMPTZ,
    step TEXT,
    jobs_in INT,
    jobs_out INT,
    errors INT,
    notes TEXT
);
