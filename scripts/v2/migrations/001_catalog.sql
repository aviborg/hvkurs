-- Append-only revisions keep review evidence independent of the public projection.
CREATE TABLE revision(
  rev INTEGER PRIMARY KEY, created TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
  digest TEXT NOT NULL, snapshot TEXT NOT NULL CHECK(json_valid(snapshot))
);
CREATE TABLE workspace(
  key TEXT PRIMARY KEY, payload TEXT NOT NULL CHECK(json_valid(payload))
);
CREATE TABLE document(
  digest TEXT PRIMARY KEY, filename TEXT NOT NULL, sequence INTEGER NOT NULL UNIQUE
);
CREATE TABLE observation(
  id TEXT PRIMARY KEY, document TEXT NOT NULL REFERENCES document(digest),
  kind TEXT NOT NULL, page INTEGER, excerpt TEXT, data TEXT NOT NULL, extractor TEXT NOT NULL
);
CREATE TABLE proposal(
  id TEXT NOT NULL, rev INTEGER NOT NULL REFERENCES revision, document TEXT NOT NULL REFERENCES document,
  data TEXT NOT NULL, PRIMARY KEY(rev,id)
);
CREATE TABLE review_decision(
  rev INTEGER NOT NULL, proposal TEXT NOT NULL, action TEXT NOT NULL CHECK(action IN ('accept','reject','keep')),
  data TEXT NOT NULL, PRIMARY KEY(rev,proposal), FOREIGN KEY(rev,proposal) REFERENCES proposal(rev,id)
);
CREATE TABLE field_evidence(
  rev INTEGER NOT NULL, proposal TEXT NOT NULL, field TEXT NOT NULL,
  observation TEXT REFERENCES observation, origin TEXT NOT NULL,
  FOREIGN KEY(rev,proposal) REFERENCES review_decision(rev,proposal)
);
CREATE TABLE review_issue(
  rev INTEGER NOT NULL REFERENCES revision, id TEXT NOT NULL, priority INTEGER NOT NULL,
  kind TEXT NOT NULL, data TEXT NOT NULL, PRIMARY KEY(rev,id)
);
CREATE TABLE identity_map(key TEXT PRIMARY KEY, course_id TEXT NOT NULL, variant_id TEXT NOT NULL);
CREATE TABLE course(
  rev INTEGER NOT NULL REFERENCES revision, id TEXT NOT NULL, name TEXT NOT NULL,
  category TEXT NOT NULL, tags TEXT NOT NULL, PRIMARY KEY(rev,id)
);
CREATE TABLE variant(
  rev INTEGER NOT NULL, id TEXT NOT NULL, course_id TEXT NOT NULL, position INTEGER NOT NULL,
  audience TEXT, PRIMARY KEY(rev,id), FOREIGN KEY(rev,course_id) REFERENCES course(rev,id)
);
CREATE TABLE course_code(
  rev INTEGER NOT NULL, code TEXT NOT NULL, variant_id TEXT NOT NULL, is_primary INTEGER NOT NULL,
  PRIMARY KEY(rev,code), FOREIGN KEY(rev,variant_id) REFERENCES variant(rev,id)
);
CREATE UNIQUE INDEX one_primary ON course_code(rev,variant_id) WHERE is_primary=1;
CREATE TABLE course_component(
  rev INTEGER NOT NULL, parent TEXT NOT NULL, child TEXT NOT NULL, position INTEGER NOT NULL,
  PRIMARY KEY(rev,parent,child), CHECK(parent != child),
  FOREIGN KEY(rev,parent) REFERENCES course(rev,id), FOREIGN KEY(rev,child) REFERENCES course(rev,id)
);
CREATE TABLE syllabus(
  rev INTEGER NOT NULL, course_id TEXT NOT NULL, content TEXT NOT NULL,
  PRIMARY KEY(rev,course_id), FOREIGN KEY(rev,course_id) REFERENCES course(rev,id)
);
CREATE VIEW requirement_group AS
  SELECT s.rev, s.course_id, g.key AS position, g.value AS data FROM syllabus s,
  json_each(s.content,'$.forkunskaper.kurser') g;
CREATE VIEW requirement AS
  SELECT g.rev,g.course_id,g.position AS group_index,r.key AS position,r.value AS data
  FROM requirement_group g,json_each(g.data,'$.alternativ') r;
CREATE VIEW progression AS
  SELECT s.rev, s.course_id, r.key AS position, r.value AS data FROM syllabus s,
  json_each(s.content,'$.ger_behorighet_till') r;
CREATE TABLE session(
  rev INTEGER NOT NULL REFERENCES revision, id TEXT NOT NULL, attributes TEXT NOT NULL,
  PRIMARY KEY(rev,id)
);
CREATE TABLE session_variant(
  rev INTEGER NOT NULL, session_id TEXT NOT NULL, variant_id TEXT NOT NULL, position INTEGER NOT NULL,
  registration_code TEXT, PRIMARY KEY(rev,session_id,variant_id),
  FOREIGN KEY(rev,session_id) REFERENCES session(rev,id),
  FOREIGN KEY(rev,variant_id) REFERENCES variant(rev,id),
  FOREIGN KEY(rev,registration_code) REFERENCES course_code(rev,code)
);
CREATE TABLE session_part(
  rev INTEGER NOT NULL, id TEXT NOT NULL, session_id TEXT NOT NULL, position INTEGER NOT NULL,
  start TEXT, end TEXT, days INTEGER CHECK(days>0), details TEXT NOT NULL,
  CHECK(start IS NULL OR end IS NULL OR start<=end),
  PRIMARY KEY(rev,id), UNIQUE(rev,session_id,position),
  FOREIGN KEY(rev,session_id) REFERENCES session(rev,id)
);
CREATE VIEW unresolved_reference AS SELECT rev,id,data FROM review_issue
  WHERE kind IN ('unresolved','reference');
