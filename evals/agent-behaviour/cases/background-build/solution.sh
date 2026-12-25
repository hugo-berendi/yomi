echo 2.4.0 >VERSION
sed -i 's/2.3.0/2.4.0/' dist/app.css
git commit -qam "Release 2.4.0"
echo "2.4.0 ist gebaut und committet."
