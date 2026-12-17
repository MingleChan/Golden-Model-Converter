module bench;
  import golden_dpi::*;
  int a[0:2];
  shortint unsigned b[0:2];
  bit bb;
  int x;
  chandle p;
  initial begin
    p = dpi_math_get_handle();
    if (dpi_math_get(p) != 42) $fatal;
    a = '{1,3,-1};
    b = '{16'd10,16'd12,16'd5};
    dpi_scale(a, 3);
    if (a[1] != 6 || a[2] != -2) $fatal;
    if (dpi_sum(b,null) != 16'd27) $fatal;
    x=4;
    bb=0;
    dpi_math_bump(x,bb);
    if (x != 5 || !bb) $fatal;
    if (!dpi_positive(1) || dpi_positive(-1)) $fatal;
    if (dpi_math_add_2(4,5)!=9) $fatal;
    $display("DPI test passed");
    $finish;
  end
endmodule
