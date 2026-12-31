foreach style, suffix : {'scalable': '.svg', 'symbolic': '-symbolic.svg'}
    icon_dir = 'hicolor' / style / 'apps'
    install_data(
        icon_dir / ('io.github.dlc4sacchi.Bioscope' + suffix),
        rename: app_id + suffix,
        install_dir: get_option('datadir') / 'icons' / icon_dir,
    )
endforeach
