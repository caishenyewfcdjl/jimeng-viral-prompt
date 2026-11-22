"""Measure image-plane motion in existing evidence frames; never verify a camera move."""
import argparse
import hashlib
import io
import json
import math
from pathlib import Path
from PIL import Image


def optional_dependencies():
    try:
        import cv2
        import numpy as np
    except ImportError as exc:
        raise RuntimeError('Optional OpenCV/NumPy unavailable; use the configured analysis_python with requirements-analysis.txt. No package was installed.') from exc
    return cv2, np


def finite(value):
    return type(value) in (int, float) and math.isfinite(value)


def sha256(raw):
    return hashlib.sha256(raw).hexdigest()


def image_measurement(first, second, cv2, np):
    """Similarity fit and photometric residual, not camera/subject attribution."""
    outcome = dict(status='insufficient', reason=None, camera_verified=False, metrics=None,
                   keypoints_first=0, keypoints_second=0, matches=0, inliers=0,
                   inlier_ratio=None, spatial_coverage=None)
    if first.shape != second.shape:
        outcome['reason'] = 'different_frame_dimensions'
        return outcome
    height, width = first.shape
    detector = cv2.ORB_create(nfeatures=1500)
    keys_a, desc_a = detector.detectAndCompute(first, None)
    keys_b, desc_b = detector.detectAndCompute(second, None)
    outcome.update(keypoints_first=len(keys_a), keypoints_second=len(keys_b))
    if desc_a is None or desc_b is None or min(len(keys_a), len(keys_b)) < 12:
        outcome['reason'] = 'low_texture_or_too_few_keypoints'
        return outcome
    candidates = cv2.BFMatcher(cv2.NORM_HAMMING).knnMatch(desc_a, desc_b, k=2)
    matches = [pair[0] for pair in candidates if len(pair) == 2 and pair[0].distance < .75 * pair[1].distance]
    # A destination feature cannot independently support several source correspondences.
    best = {}
    for match in matches:
        if match.trainIdx not in best or match.distance < best[match.trainIdx].distance:
            best[match.trainIdx] = match
    matches = list(best.values())
    outcome['matches'] = len(matches)
    if len(matches) < 12:
        outcome['reason'] = 'too_few_unambiguous_matches'
        return outcome
    points_a = np.float32([keys_a[m.queryIdx].pt for m in matches])
    points_b = np.float32([keys_b[m.trainIdx].pt for m in matches])
    matrix, mask = cv2.estimateAffinePartial2D(points_a, points_b, method=cv2.RANSAC,
                                             ransacReprojThreshold=2.0, maxIters=2000,
                                             confidence=.99, refineIters=10)
    if matrix is None or mask is None or not np.isfinite(matrix).all():
        outcome['reason'] = 'similarity_fit_failed'
        return outcome
    selected = mask.ravel().astype(bool)
    inliers = int(selected.sum())
    ratio = inliers / len(matches)
    coverage = float(cv2.contourArea(cv2.convexHull(points_a[selected]))) / (width * height) if inliers >= 3 else 0.0
    outcome.update(inliers=inliers, inlier_ratio=ratio, spatial_coverage=coverage)
    if inliers < 8 or ratio < .35 or coverage < .02:
        outcome['reason'] = 'weak_or_spatially_limited_fit'
        return outcome
    a, b = float(matrix[0, 0]), float(matrix[1, 0])
    scale, rotation = math.hypot(a, b), math.degrees(math.atan2(b, a))
    center = np.array([width / 2, height / 2])
    displacement = matrix[:, :2] @ center + matrix[:, 2] - center
    projected = points_a @ matrix[:, :2].T + matrix[:, 2]
    residual = np.linalg.norm(projected[selected] - points_b[selected], axis=1)
    aligned = cv2.warpAffine(first, matrix, (width, height), flags=cv2.INTER_LINEAR)
    valid = cv2.warpAffine(np.ones_like(first), matrix, (width, height), flags=cv2.INTER_NEAREST) > 0
    overlap = float(valid.mean())
    if overlap < .2:
        outcome['reason'] = 'too_little_overlap'
        return outcome
    differences = np.abs(second.astype(np.float32) - aligned.astype(np.float32))[valid]
    metrics = dict(origin_translation_px=[float(matrix[0, 2]), float(matrix[1, 2])],
                   center_displacement_px=[float(v) for v in displacement],
                   center_displacement_normalized=[float(displacement[0] / width), float(displacement[1] / height)],
                   scale=scale, rotation_degrees=rotation,
                   median_inlier_residual_px=float(np.median(residual)), overlap_fraction=overlap,
                   aligned_mean_absolute_change=float(differences.mean() / 255),
                   aligned_changed_fraction_over_20=float((differences > 20).mean()),
                   unaligned_mean_absolute_change=float(np.abs(second.astype(np.float32) - first.astype(np.float32)).mean() / 255),
                   affine_first_to_second=matrix.tolist())
    outcome.update(status='measured', reason=None, metrics=metrics)
    return outcome


def probe(manifest_file, max_gap=.35, max_frames=300, max_pairs=299):
    if not finite(max_gap) or max_gap <= 0:
        raise ValueError('max_gap must be finite and positive')
    if any(type(v) is not int or not 1 <= v <= 10000 for v in (max_frames, max_pairs)):
        raise ValueError('frame/pair limits must be integers from 1 to 10000')
    cv2, np = optional_dependencies()
    manifest_file = Path(manifest_file).resolve(strict=True)
    root, raw = manifest_file.parent, manifest_file.read_bytes()
    data = json.loads(raw.decode('utf-8-sig'))
    if not isinstance(data, dict) or data.get('status') != 'evidence_ready':
        raise ValueError('manifest must be an evidence_ready object')
    frames, cuts, duration = data.get('frames'), data.get('candidate_cuts', []), data.get('duration')
    if not finite(duration) or duration <= 0:
        raise ValueError('invalid manifest duration')
    if not isinstance(frames, list) or not frames:
        raise ValueError('manifest frames must be a nonempty list')
    if len(frames) > max_frames or len(frames) - 1 > max_pairs:
        raise ValueError('frame or pair limit exceeded; no silent truncation')
    if not isinstance(cuts, list) or not all(finite(t) and 0 < t < duration for t in cuts):
        raise ValueError('invalid candidate_cuts')
    entries, pairs, previous = [], [], -1
    previous_image = None
    for index, frame in enumerate(frames):
        if not isinstance(frame, dict) or not finite(frame.get('time')) or not 0 <= frame['time'] < duration:
            raise ValueError(f'frame[{index}] has invalid time')
        if frame['time'] < previous:
            raise ValueError('frames must be in nondecreasing source-time order')
        previous = frame['time']
        if not isinstance(frame.get('file'), str) or not frame['file']:
            raise ValueError(f'frame[{index}] missing file')
        path = (root / frame['file']).resolve(strict=True)
        try:
            relative = path.relative_to(root)
        except ValueError as exc:
            raise ValueError('frame path escapes evidence directory') from exc
        if path.stat().st_size > 20 * 1024 * 1024:
            raise ValueError('frame exceeds 20 MiB byte limit')
        image_raw = path.read_bytes()
        # Inspect dimensions without decoding pixels: compressed byte limits alone
        # cannot bound the allocation performed by OpenCV's decoder.
        try:
            with Image.open(io.BytesIO(image_raw)) as header:
                if header.width * header.height > 16_000_000:
                    raise ValueError('frame exceeds 16 megapixel limit before decoding')
        except Image.DecompressionBombError as exc:
            raise ValueError('frame exceeds 16 megapixel limit before decoding') from exc
        image = cv2.imdecode(np.frombuffer(image_raw, np.uint8), cv2.IMREAD_GRAYSCALE)
        if image is None or image.size > 16_000_000:
            raise ValueError('frame is undecodable or exceeds 16 megapixel limit')
        entries.append(dict(index=index, time=frame['time'], file=relative.as_posix(),
                            sha256=sha256(image_raw), width=int(image.shape[1]), height=int(image.shape[0]),
                            shot_id=frame.get('shot_id')))
        if index:
            first, second = entries[-2:]
            delta = second['time'] - first['time']
            crossed = [cut for cut in cuts if first['time'] < cut <= second['time']]
            reason = None
            if delta <= 0:
                reason = 'duplicate_time'
            elif crossed:
                reason = 'crosses_candidate_cut'
            elif first['shot_id'] is not None and second['shot_id'] is not None and first['shot_id'] != second['shot_id']:
                reason = 'different_shot'
            elif delta > max_gap:
                reason = 'gap_exceeds_max_gap'
            pair = dict(first_index=index - 1, second_index=index, start=first['time'], end=second['time'],
                        delta_seconds=delta, candidate_cuts_crossed=crossed)
            if reason:
                pair.update(status='skipped', reason=reason, metrics=None, camera_verified=False)
            else:
                pair.update(image_measurement(previous_image, image, cv2, np))
            pairs.append(pair)
        # Keep at most the adjacent two decoded images, not the entire video sample set.
        previous_image = image
    # Serialize before reserving output, refusing any accidental non-finite measurement.
    report = dict(schema_version=1, source_manifest_sha256=sha256(raw),
                  source_video_sha256=data.get('source_sha256'), source_video_independently_verified=False,
                  sampling_times_are_approximate=data.get('sampling_times_are_approximate', True),
                  camera_verified=False, semantic_review='unreviewed',
                  scope='2D correspondence only; camera, subject motion and digital crop attribution unresolved',
                  method='ORB + ratio filtering + RANSAC similarity affine',
                  library_versions=dict(opencv=cv2.__version__, numpy=np.__version__),
                  parameters=dict(max_gap=max_gap, max_frames=max_frames, max_pairs=max_pairs,
                                  orb_features=1500, ratio_test=.75, ransac_threshold_px=2,
                                  min_matches=12, min_inliers=8, min_inlier_ratio=.35,
                                  min_spatial_coverage=.02, max_frame_bytes=20 * 1024 * 1024,
                                  max_frame_pixels=16_000_000),
                  frames=entries, pairs=pairs,
                  counts={key: sum(p['status'] == key for p in pairs) for key in ('measured', 'insufficient', 'skipped')})
    json.dumps(report, allow_nan=False)
    return report


def write_report(report, output):
    raw = (json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False) + '\n').encode('utf-8')
    output = Path(output)
    with output.open('xb') as handle:
        try:
            handle.write(raw)
        except BaseException:
            handle.close()
            output.unlink()
            raise


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--manifest', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--max-gap', type=float, default=.35)
    parser.add_argument('--max-frames', type=int, default=300)
    parser.add_argument('--max-pairs', type=int, default=299)
    args = parser.parse_args()
    try:
        report = probe(args.manifest, args.max_gap, args.max_frames, args.max_pairs)
        write_report(report, args.output)
        print(json.dumps(dict(output=str(args.output.resolve()), counts=report['counts'], camera_verified=False)))
    except (OSError, ValueError, TypeError, RuntimeError, KeyError) as exc:
        parser.exit(1, f'Motion measurement failed: {exc}\n')


if __name__ == '__main__':
    main()
