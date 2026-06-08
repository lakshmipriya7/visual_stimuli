function out_path = make_condition_config(p, output_dir)
% MAKE_CONDITION_CONFIG  Write a condition YAML config from a parameter struct.
%
%   out_path = make_condition_config(p)
%   out_path = make_condition_config(p, output_dir)
%
%   Use default_cond_params() (in example_make_conditions.m) to get
%   a pre-filled starting struct with all fields documented.
%
% FILENAME
%   {prefix}_{hz}hz_t{trial:03d}.yaml
%   e.g.  cond_3hz_t001.yaml

    if nargin < 2 || isempty(output_dir)
        output_dir = fullfile(pwd, 'incoming');
    end
    if ~exist(output_dir, 'dir'), mkdir(output_dir); end

    % frames_per_cycle (frame-based, no drift)
    fpc = max(2, round(p.display_hz / p.flicker_hz));

    fname    = sprintf('%s_%dhz_t%03d.yaml', ...
                       p.filename_prefix, round(p.flicker_hz), p.trial_number);
    out_path = fullfile(output_dir, fname);

    if exist(out_path, 'file')
        warning('make_condition_config:overwrite', 'Overwriting: %s', fname);
    end

    fid = fopen(out_path, 'w', 'n', 'UTF-8');
    if fid == -1
        error('Cannot open: %s', out_path);
    end

    try
        fprintf(fid, '# %s\n', fname);
        fprintf(fid, '# Acceptance Angle Monitor - Condition Config\n');
        fprintf(fid, '# Generated: %s\n', datestr(now, 'yyyy-mm-dd HH:MM:SS'));
        fprintf(fid, '# %.1f Hz %s | frames/cycle=%d | trial %03d\n\n', ...
                p.flicker_hz, p.flicker_mode, fpc, p.trial_number);

        % monitor
        fprintf(fid, 'monitor:\n');
        fprintf(fid, '  monitor_index: %d\n',         p.monitor_index);
        fprintf(fid, '  resolution_x: %d\n',          p.resolution_x);
        fprintf(fid, '  resolution_y: %d\n',          p.resolution_y);
        fprintf(fid, '  width_cm: %.4f\n',            p.width_cm);
        fprintf(fid, '  viewing_distance_cm: %.4f\n', p.viewing_distance_cm);
        fprintf(fid, '  fullscreen: %s\n',            b2s(p.fullscreen));
        fprintf(fid, '  display_hz: %d\n\n',          p.display_hz);

        % display
        fprintf(fid, 'display:\n');
        fprintf(fid, '  gamma: %.2f\n\n',  p.gamma);

        % calibration
        fprintf(fid, 'calibration:\n');
        fprintf(fid, '  enabled: %s\n',    b2s(p.lut_enabled));
        fprintf(fid, '  lut_file: %s\n\n', p.lut_file);

        % background
        fprintf(fid, 'background:\n');
        fprintf(fid, '  luminance: %.4f\n\n', p.bg_luminance);

        % run
        fprintf(fid, 'run:\n');
        fprintf(fid, '  duration_s: %.1f\n\n', p.run_duration_s);

        % s2
        fprintf(fid, 's2:\n');
        fprintf(fid, '  width_deg: %.4f\n',         p.s2_width_deg);
        fprintf(fid, '  min_luminance: %.4f\n',      clamp01(p.s2_min));
        fprintf(fid, '  max_luminance: %.4f\n',      clamp01(p.s2_max));
        fprintf(fid, '  flicker_mode: %s\n',         p.flicker_mode);
        fprintf(fid, '  flicker_hz: %.4f\n',         p.flicker_hz);
        fprintf(fid, '  flicker_on_start: %s\n',     b2s(p.s2_flicker_on_start));
        fprintf(fid, '  static_luminance: %.4f\n',   clamp01(p.s2_static_luminance));
        fprintf(fid, '  edge_blur_deg: %.4f\n\n',    p.s2_edge_blur_deg);

        % flankers
        fprintf(fid, 'flankers:\n');
        fprintf(fid, '  symmetric: %s\n', b2s(p.flankers_symmetric));
        if p.flankers_symmetric
            fprintf(fid, '  luminance: %.4f\n',               clamp01(p.flanker_luminance));
            fprintf(fid, '  width_deg: %.4f\n',               p.flanker_width_deg);
            fprintf(fid, '  inter_stripe_distance_deg: %.4f\n', p.inter_stripe_dist_deg);
        else
            fprintf(fid, '  inter_stripe_distance_deg: %.4f\n', p.inter_stripe_dist_deg);
        end
        fprintf(fid, '  edge_blur_deg: %.4f\n', p.flanker_edge_blur_deg);
        fprintf(fid, '  s1:\n');
        fprintf(fid, '    luminance: %.4f\n',   clamp01(p.s1_luminance));
        fprintf(fid, '    width_deg: %.4f\n',   p.s1_width_deg);
        fprintf(fid, '    distance_deg: %.4f\n', p.inter_stripe_dist_deg);
        fprintf(fid, '  s3:\n');
        fprintf(fid, '    luminance: %.4f\n',   clamp01(p.s3_luminance));
        fprintf(fid, '    width_deg: %.4f\n',   p.s3_width_deg);
        fprintf(fid, '    distance_deg: %.4f\n\n', p.inter_stripe_dist_deg);

        % sweep
        fprintf(fid, 'sweep:\n');
        fprintf(fid, '  enabled: %s\n',    b2s(p.sweep_enabled));
        fprintf(fid, '  start_deg: %.4f\n', p.sweep_start_deg);
        fprintf(fid, '  end_deg: %.4f\n',   p.sweep_end_deg);
        fprintf(fid, '  period_s: %.1f\n',  p.sweep_period_s);
        fprintf(fid, '  shape: %s\n\n',     p.sweep_shape);

        % sync square
        fprintf(fid, 'sync_square:\n');
        fprintf(fid, '  enabled: %s\n',   b2s(p.sync_enabled));
        fprintf(fid, '  size_px: %d\n',   p.sync_size_px);
        fprintf(fid, '  anchor: %s\n',    p.sync_anchor);
        fprintf(fid, '  margin_px: %d\n', p.sync_margin_px);
        fprintf(fid, '  color: [%d, %d, %d]\n', ...
                p.sync_color(1), p.sync_color(2), p.sync_color(3));
        fprintf(fid, '  mode: %s\n\n',    p.sync_mode);

        % logging
        fprintf(fid, 'logging:\n');
        fprintf(fid, '  log_dir: %s\n',           p.log_dir);
        fprintf(fid, '  log_every_n_frames: %d\n', p.log_every_n_frames);

        fclose(fid);
    catch e
        fclose(fid);
        rethrow(e);
    end

    % Print summary with contrast metrics
    mich = (p.s2_max - p.s2_min) / (p.s2_max + p.s2_min + eps);
    s2_mean = (p.s2_min + p.s2_max) / 2;
    web_s2 = (s2_mean - p.bg_luminance) / (p.bg_luminance + eps);
    fl_lum = p.flanker_luminance;
    if ~p.flankers_symmetric, fl_lum = p.s1_luminance; end
    web_fl = (fl_lum - p.bg_luminance) / (p.bg_luminance + eps);

    fprintf('  Written: %s\n', out_path);
    fprintf('    S2: [%.3f, %.3f]  Michelson=%.3f  Weber(mean)=%.3f\n', ...
            p.s2_min, p.s2_max, mich, web_s2);
    fprintf('    Flanker: %.3f  Weber=%.3f  d=%.2f deg\n', ...
            fl_lum, web_fl, p.inter_stripe_dist_deg);
    fprintf('    frames/cycle=%d  (%.4f Hz effective at %d Hz)\n', ...
            fpc, p.display_hz/fpc, p.display_hz);
end

function s = b2s(b)
    if b, s = 'true'; else, s = 'false'; end
end

function v = clamp01(v)
    v = max(0.0, min(1.0, v));
end
