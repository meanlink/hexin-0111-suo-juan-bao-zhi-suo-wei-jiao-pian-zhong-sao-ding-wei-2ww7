-- 折痕条带：登记折痕位置，校尺按折痕两边分别核准。
CREATE TABLE creases (
    strip TEXT NOT NULL REFERENCES strips(strip),
    after_frame INTEGER NOT NULL,
    detail TEXT NOT NULL,
    PRIMARY KEY(strip, after_frame)
);

-- 一把尺只覆盖折痕的一边（无折痕条带为 full），同一时刻一条条带只挂一把在用尺。
-- 历史核准行（mounted=0）保留，供交班与审计查询上次核准的帧段。
CREATE TABLE rulers_v2 (
    strip TEXT NOT NULL REFERENCES strips(strip),
    side TEXT NOT NULL CHECK(side IN ('full','left','right')),
    edition INTEGER NOT NULL,
    slope REAL NOT NULL,
    intercept REAL NOT NULL,
    worst REAL NOT NULL CHECK(worst>=0),
    anchors INTEGER NOT NULL CHECK(anchors>=3),
    marker_digest TEXT NOT NULL,
    strip_revision INTEGER NOT NULL,
    mounted INTEGER NOT NULL CHECK(mounted IN (0,1)),
    cover_first_frame INTEGER NOT NULL,
    cover_last_frame INTEGER NOT NULL,
    PRIMARY KEY(strip, side, edition)
);
CREATE INDEX rulers_live ON rulers_v2(strip, mounted);

-- marker_digest 在应用层按排序后的 (frame,pixel) 元组列表计算，
-- SQL 无法复现该哈希，因此迁移行的摘要先置空，首次检查时由应用层补齐。
INSERT INTO rulers_v2
    (strip, side, edition, slope, intercept, worst, anchors, marker_digest,
     strip_revision, mounted, cover_first_frame, cover_last_frame)
SELECT r.strip, 'full', r.edition, r.slope, r.intercept, r.worst, r.anchors,
       '', r.strip_revision, 1, s.first_frame, s.last_frame
FROM rulers r JOIN strips s ON s.strip = r.strip;

DROP TABLE rulers;
ALTER TABLE rulers_v2 RENAME TO rulers;
