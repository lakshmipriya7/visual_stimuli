function generate_monitor_lut(varargin)
% GENERATE_MONITOR_LUT  Create a monitor calibration LUT CSV file.
%
%   generate_monitor_lut()
%   generate_monitor_lut('gamma', 2.2)
%   generate_monitor_lut('measured', input_vals, output_vals)
%   generate_monitor_lut('linear')
%
% MODES
%   'linear'   (default) — no correction, input = output
%   'gamma'    — simple power-law correction
%                usage: generate_monitor_lut('gamma', 2.2)
%   'measured' — from actual photometer measurements
%                input_vals:  pixel values you sent [0,1]
%                output_vals: measured luminance you got [0,1]
%                The function inverts this to build the correction LUT.
%
% OUTPUT
%   calibration/monitor_lut.csv
%   Two columns: input [0,1], output [0,1]
%   256 entries (one per 8-bit level)
%
% EXAMPLE — gamma correction:
%   generate_monitor_lut('gamma', 2.2)
%
% EXAMPLE — from photometer measurements:
%   % You sent these pixel values (0-1) and measured these luminances (cd/m2):
%   pixel_sent  = [0, 0.1, 0.2, ..., 1.0];
%   lum_measured = [0, 0.5, 3.2, ..., 100.0];
%   % Normalise measured luminance to [0,1]:
%   lum_norm = lum_measured / max(lum_measured);
%   generate_monitor_lut('measured', pixel_sent, lum_norm)

    n      = 256;
    x      = linspace(0, 1, n);   % input values [0,1]
    mode   = 'linear';
    gamma  = 1.0;
    meas_x = [];
    meas_y = [];

    % Parse arguments
    i = 1;
    while i <= numel(varargin)
        switch lower(varargin{i})
            case 'linear'
                mode = 'linear';
            case 'gamma'
                mode  = 'gamma';
                gamma = varargin{i+1};
                i = i + 1;
            case 'measured'
                mode   = 'measured';
                meas_x = varargin{i+1};
                meas_y = varargin{i+2};
                i = i + 2;
        end
        i = i + 1;
    end

    % Compute output (corrected pixel values)
    switch mode
        case 'linear'
            y = x;
            fprintf('  LUT mode: linear (no correction)\n');

        case 'gamma'
            % Standard gamma correction: out = in ^ (1/gamma)
            y = x .^ (1 / gamma);
            fprintf('  LUT mode: gamma=%.2f correction\n', gamma);

        case 'measured'
            % Invert the measured response curve.
            % meas_x: pixel values sent (0-1)
            % meas_y: normalised luminance measured (0-1)
            % We want: given a desired luminance, what pixel to send?
            % Interpolate the inverse: y = interp(desired_lum, meas_y, meas_x)
            y = interp1(meas_y, meas_x, x, 'linear', 'extrap');
            y = max(0, min(1, y));
            fprintf('  LUT mode: measured (inverted from %d data points)\n', ...
                    numel(meas_x));
    end

    % Write CSV
    out_dir = 'calibration';
    if ~exist(out_dir, 'dir'), mkdir(out_dir); end
    out_path = fullfile(out_dir, 'monitor_lut.csv');

    fid = fopen(out_path, 'w', 'n', 'UTF-8');
    fprintf(fid, 'input,output\n');
    for k = 1:n
        fprintf(fid, '%.6f,%.6f\n', x(k), y(k));
    end
    fclose(fid);

    fprintf('  Written: %s  (%d entries)\n', out_path, n);
    fprintf('  To enable: set calibration.enabled: true in experiment.yaml\n');
    fprintf('  and set calibration.lut_file: calibration/monitor_lut.csv\n');

    % Quick plot
    figure;
    plot(x, y, 'b-', 'LineWidth', 2); hold on;
    plot([0 1], [0 1], 'k--');
    xlabel('Input luminance (requested)');
    ylabel('Output pixel value (corrected)');
    title(sprintf('Monitor LUT — %s', mode));
    legend('LUT', 'Linear (no correction)');
    grid on;
end
