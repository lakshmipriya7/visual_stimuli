function p = default_cond_params()
% DEFAULT_COND_PARAMS  Return default condition parameter struct.
%
%   p = default_cond_params()
%
%   Edit fields then pass to make_condition_config:
%
%     p = default_cond_params();
%     p.trial_number  = 1;
%     p.flicker_hz    = 6;
%     p.s2_min        = 0.2;
%     p.s2_max        = 0.8;
%     make_condition_config(p, 'incoming');
%
% FIELD REFERENCE
% ---------------------------------------------------------------
% File
%   filename_prefix       string   output filename prefix
%   trial_number          int      trial number -> t001, t002...
%
% Monitor
%   monitor_index         int      0=primary, 1=secondary
%   resolution_x          int      horizontal pixels
%   resolution_y          int      vertical pixels
%   width_cm              float    physical screen width in cm
%   viewing_distance_cm   float    eye-to-screen distance in cm
%   fullscreen            logical
%   display_hz            int      monitor refresh rate in Hz
%
% Display / calibration
%   gamma                 float    1.0=no correction
%   lut_enabled           logical  true=use LUT file
%   lut_file              string   path to calibration CSV
%
% Background
%   bg_luminance          float    [0,1]
%
% Run
%   run_duration_s        float    seconds (0=until ESC)
%
% S2 (centre stripe)
%   s2_width_deg          float    width in degrees
%   s2_min                float    [0,1] minimum luminance during flicker
%   s2_max                float    [0,1] maximum luminance during flicker
%   flicker_mode          string   'sine' or 'square'
%   flicker_hz            float    frequency in Hz
%                                  frames_per_cycle = round(display_hz/hz)
%   s2_flicker_on_start   logical
%   s2_static_luminance   float    [0,1] luminance when flicker OFF
%   s2_edge_blur_deg      float    soft edge width in degrees (0=hard)
%
% Flankers
%   flankers_symmetric    logical  true=S1 and S3 identical
%   flanker_luminance     float    [0,1] used when symmetric=true
%   s1_luminance          float    [0,1] used when symmetric=false
%   s3_luminance          float    [0,1] used when symmetric=false
%   flanker_width_deg     float    width in degrees (symmetric)
%   s1_width_deg          float    S1 width (asymmetric)
%   s3_width_deg          float    S3 width (asymmetric)
%   inter_stripe_dist_deg float    gap in degrees (negative=overlap)
%   flanker_edge_blur_deg float    soft edge in degrees (0=hard)
%
% Sweep
%   sweep_enabled         logical
%   sweep_start_deg       float
%   sweep_end_deg         float
%   sweep_period_s        float
%   sweep_shape           string   'cosine' or 'triangle'
%
% Sync square
%   sync_enabled          logical
%   sync_size_px          int
%   sync_anchor           string   e.g. 'bottom_left'
%   sync_margin_px        int
%   sync_color            [R G B]  0-255 each
%   sync_mode             string   'square_wave' or 'pulse'
%
% Logging
%   log_dir               string
%   log_every_n_frames    int      log one row every N frames

    % File
    p.filename_prefix           = 'cond';
    p.trial_number              = 1;

    % Monitor
    p.monitor_index             = 0;
    p.resolution_x              = 960;
    p.resolution_y              = 1080;
    p.width_cm                  = 15.50;
    p.viewing_distance_cm       = 57.0;
    p.fullscreen                = false;
    p.display_hz                = 60;

    % Display / calibration
    p.gamma                     = 1.0;
    p.lut_enabled               = false;
    p.lut_file                  = 'calibration/monitor_lut.csv';

    % Background
    p.bg_luminance              = 0.5;

    % Run
    p.run_duration_s            = 30.0;

    % S2
    p.s2_width_deg              = 2.0;
    p.s2_min                    = 0.2;    % minimum luminance
    p.s2_max                    = 0.8;    % maximum luminance
    p.flicker_mode              = 'sine';
    p.flicker_hz                = 3.0;
    p.s2_flicker_on_start       = true;
    p.s2_static_luminance       = 0.5;
    p.s2_edge_blur_deg          = 0.0;

    % Flankers
    p.flankers_symmetric        = true;
    p.flanker_luminance         = 0.7;    % symmetric mode
    p.s1_luminance              = 0.7;    % asymmetric mode
    p.s3_luminance              = 0.7;
    p.flanker_width_deg         = 2.0;
    p.s1_width_deg              = 2.0;
    p.s3_width_deg              = 2.0;
    p.inter_stripe_dist_deg     = 3.0;
    p.flanker_edge_blur_deg     = 0.0;

    % Sweep
    p.sweep_enabled             = false;
    p.sweep_start_deg           = 3.0;
    p.sweep_end_deg             = -1.0;
    p.sweep_period_s            = 20.0;
    p.sweep_shape               = 'cosine';

    % Sync square
    p.sync_enabled              = true;
    p.sync_size_px              = 30;
    p.sync_anchor               = 'bottom_left';
    p.sync_margin_px            = 0;
    p.sync_color                = [255 255 255];
    p.sync_mode                 = 'square_wave';

    % Logging
    p.log_dir                   = 'logs';
    p.log_every_n_frames        = 6;
end
